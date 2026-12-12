"""Deadline-Based Penalty & Negative Marking Service.

All penalty calculations happen strictly on the backend from database timestamps and teacher-configured
policies. Original marks are never overwritten; `StudentPenalty` stores original_marks, penalty_marks,
final_marks, and xp_deduction separately with a unique constraint on (activity_type, activity_id, student_id)
so duplicate penalties and duplicate XP deductions are structurally impossible.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.grading.comparison import TERMINAL_STATUSES
from app.models import (
    AcademicPractical,
    AcademicPracticalStudent,
    Assignment,
    AssignmentProblem,
    AssignmentStudent,
    CodingTest,
    CodingTestProblem,
    CodingTestStudent,
    PenaltyEvent,
    PenaltyPolicy,
    StudentPenalty,
    Submission,
    User,
)

VALID_ACTIVITY_TYPES = ("assignment", "practical", "coding_test")
COMPLETED_TEST_STATUSES = ("submitted", "completed")


def default_policy_values(activity_type: str) -> Dict[str, Any]:
    """Recommended default penalty policy per activity type."""
    if activity_type == "coding_test":
        return {
            "enabled": False,
            "grace_minutes": 0,
            "penalty_percent": 10.0,
            "period_hours": 24.0,
            "max_penalty_percent": 100.0,
            "xp_penalty_per_period": 0,
            "max_xp_penalty": 0,
            "missed_xp_penalty": 0,
            "allow_late_submission": False,
            "final_deadline": None,
        }
    return {
        "enabled": False,
        "grace_minutes": 0,
        "penalty_percent": 5.0,
        "period_hours": 24.0,
        "max_penalty_percent": 25.0,
        "xp_penalty_per_period": 0,
        "max_xp_penalty": 0,
        "missed_xp_penalty": 0,
        "allow_late_submission": True,
        "final_deadline": None,
    }


def _as_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def get_policy(db: Session, activity_type: str, activity_id: int) -> Optional[PenaltyPolicy]:
    return (
        db.query(PenaltyPolicy)
        .filter(
            PenaltyPolicy.activity_type == activity_type,
            PenaltyPolicy.activity_id == activity_id,
        )
        .first()
    )


def policy_to_dict(policy: Optional[PenaltyPolicy], activity_type: str, activity_id: int) -> Dict[str, Any]:
    if policy is None:
        defaults = default_policy_values(activity_type)
        return {
            "id": None,
            "activity_type": activity_type,
            "activity_id": activity_id,
            **defaults,
        }
    return {
        "id": policy.id,
        "activity_type": policy.activity_type,
        "activity_id": policy.activity_id,
        "enabled": bool(policy.enabled),
        "grace_minutes": int(policy.grace_minutes or 0),
        "penalty_percent": float(policy.penalty_percent or 0.0),
        "period_hours": float(policy.period_hours or 24.0),
        "max_penalty_percent": float(policy.max_penalty_percent or 0.0),
        "xp_penalty_per_period": int(policy.xp_penalty_per_period or 0),
        "max_xp_penalty": int(policy.max_xp_penalty or 0),
        "missed_xp_penalty": int(policy.missed_xp_penalty or 0),
        "allow_late_submission": bool(policy.allow_late_submission),
        "final_deadline": policy.final_deadline,
        "updated_at": policy.updated_at,
    }


def upsert_policy(
    db: Session,
    activity_type: str,
    activity_id: int,
    data: Dict[str, Any],
    actor_id: Optional[int] = None,
) -> PenaltyPolicy:
    if activity_type not in VALID_ACTIVITY_TYPES:
        raise ValueError(f"Unsupported activity_type '{activity_type}'.")

    defaults = default_policy_values(activity_type)
    policy = get_policy(db, activity_type, activity_id)
    if policy is None:
        policy = PenaltyPolicy(
            activity_type=activity_type,
            activity_id=activity_id,
            **defaults,
        )
        db.add(policy)

    if "enabled" in data and data["enabled"] is not None:
        policy.enabled = bool(data["enabled"])
    if "grace_minutes" in data and data["grace_minutes"] is not None:
        policy.grace_minutes = max(0, int(data["grace_minutes"]))
    if "penalty_percent" in data and data["penalty_percent"] is not None:
        policy.penalty_percent = max(0.0, min(100.0, float(data["penalty_percent"])))
    if "period_hours" in data and data["period_hours"] is not None:
        policy.period_hours = max(0.25, min(720.0, float(data["period_hours"])))
    if "max_penalty_percent" in data and data["max_penalty_percent"] is not None:
        policy.max_penalty_percent = max(0.0, min(100.0, float(data["max_penalty_percent"])))
    if "xp_penalty_per_period" in data and data["xp_penalty_per_period"] is not None:
        policy.xp_penalty_per_period = max(0, int(data["xp_penalty_per_period"]))
    if "max_xp_penalty" in data and data["max_xp_penalty"] is not None:
        policy.max_xp_penalty = max(0, int(data["max_xp_penalty"]))
    if "missed_xp_penalty" in data and data["missed_xp_penalty"] is not None:
        policy.missed_xp_penalty = max(0, int(data["missed_xp_penalty"]))
    if "allow_late_submission" in data and data["allow_late_submission"] is not None:
        policy.allow_late_submission = bool(data["allow_late_submission"])
    if "final_deadline" in data:
        policy.final_deadline = _as_naive_utc(data["final_deadline"])
    if actor_id is not None:
        policy.updated_by = actor_id

    db.flush()
    return policy


def check_late_submission_allowed(
    db: Session,
    activity_type: str,
    activity_id: int,
    deadline: Optional[datetime],
    now: Optional[datetime] = None,
) -> Tuple[bool, Optional[str]]:
    """
    Validate whether a student is allowed to submit right now given the activity's deadline & penalty policy.
    Returns (allowed, reason_if_blocked).
    """
    now_dt = _as_naive_utc(now or datetime.utcnow())
    dl = _as_naive_utc(deadline)
    policy = get_policy(db, activity_type, activity_id)

    if policy is None or not policy.enabled:
        return True, None

    if dl is None:
        return True, None

    grace_cutoff = dl + timedelta(minutes=int(policy.grace_minutes or 0))
    if now_dt <= grace_cutoff:
        return True, None

    if not policy.allow_late_submission:
        return False, "The deadline for this activity has passed and late submissions are not permitted."

    final_dl = _as_naive_utc(policy.final_deadline)
    if final_dl is not None and now_dt > final_dl:
        return False, "The final late-submission deadline for this activity has passed."

    return True, None


def compute_penalty_math(
    *,
    policy: PenaltyPolicy,
    deadline: Optional[datetime],
    submitted_at: Optional[datetime],
    original_marks: float,
    max_marks: float,
    is_missed: bool,
) -> Dict[str, Any]:
    """
    Pure penalty calculation.
    Returns status ('on_time' | 'late' | 'missed'), late_minutes, periods_late,
    penalty_percent, penalty_marks, final_marks, xp_deduction.
    """
    dl = _as_naive_utc(deadline)
    sub = _as_naive_utc(submitted_at)
    orig = max(0.0, round(float(original_marks or 0.0), 2))
    mx = max(0.0, round(float(max_marks or 0.0), 2))

    if not policy.enabled or dl is None:
        return {
            "status": "on_time",
            "late_minutes": 0,
            "periods_late": 0,
            "penalty_percent": 0.0,
            "original_marks": orig,
            "penalty_marks": 0.0,
            "final_marks": orig,
            "max_marks": mx,
            "xp_deduction": 0,
        }

    grace_mins = max(0, int(policy.grace_minutes or 0))
    grace_cutoff = dl + timedelta(minutes=grace_mins)

    if is_missed or sub is None:
        xp_ded = max(0, int(policy.missed_xp_penalty or 0))
        if xp_ded == 0 and int(policy.max_xp_penalty or 0) > 0:
            xp_ded = int(policy.max_xp_penalty)
        if policy.max_xp_penalty and policy.max_xp_penalty > 0:
            xp_ded = min(xp_ded, int(policy.max_xp_penalty))
        return {
            "status": "missed",
            "late_minutes": 0,
            "periods_late": 0,
            "penalty_percent": 100.0,
            "original_marks": 0.0,
            "penalty_marks": round(mx, 2),
            "final_marks": 0.0,
            "max_marks": mx,
            "xp_deduction": xp_ded,
        }

    if sub <= grace_cutoff:
        return {
            "status": "on_time",
            "late_minutes": 0,
            "periods_late": 0,
            "penalty_percent": 0.0,
            "original_marks": orig,
            "penalty_marks": 0.0,
            "final_marks": orig,
            "max_marks": mx,
            "xp_deduction": 0,
        }

    late_seconds = (sub - grace_cutoff).total_seconds()
    late_minutes = max(1, int(math.ceil(late_seconds / 60.0)))
    period_hours = max(0.25, float(policy.period_hours or 24.0))
    periods_late = max(1, int(math.ceil(late_seconds / (period_hours * 3600.0))))

    raw_pct = periods_late * max(0.0, float(policy.penalty_percent or 0.0))
    cap_pct = max(0.0, min(100.0, float(policy.max_penalty_percent or 0.0)))
    effective_pct = round(min(raw_pct, cap_pct), 2)

    penalty_marks = round(orig * (effective_pct / 100.0), 2)
    final_marks = round(max(0.0, orig - penalty_marks), 2)

    xp_per = max(0, int(policy.xp_penalty_per_period or 0))
    xp_ded = periods_late * xp_per
    if policy.max_xp_penalty and int(policy.max_xp_penalty) > 0:
        xp_ded = min(xp_ded, int(policy.max_xp_penalty))

    return {
        "status": "late",
        "late_minutes": late_minutes,
        "periods_late": periods_late,
        "penalty_percent": effective_pct,
        "original_marks": orig,
        "penalty_marks": penalty_marks,
        "final_marks": final_marks,
        "max_marks": mx,
        "xp_deduction": int(xp_ded),
    }


def _record_event(
    db: Session,
    penalty: StudentPenalty,
    event_type: str,
    actor_id: Optional[int],
    detail: Dict[str, Any],
) -> None:
    db.add(
        PenaltyEvent(
            student_penalty_id=penalty.id,
            event_type=event_type,
            actor_id=actor_id,
            detail=json.dumps(detail, default=str),
        )
    )


def _upsert_student_penalty(
    db: Session,
    *,
    activity_type: str,
    activity_id: int,
    student_id: int,
    policy: PenaltyPolicy,
    deadline: Optional[datetime],
    submitted_at: Optional[datetime],
    calc: Dict[str, Any],
    now: datetime,
) -> Optional[StudentPenalty]:
    """
    Idempotently create or update a StudentPenalty row.
    - If calc['status'] == 'on_time': clears any existing non-cleared record (unless excused).
    - Preserves `excused=True` so teacher excuses are never silently overwritten.
    - Only writes a PenaltyEvent when something actually changed.
    """
    existing = (
        db.query(StudentPenalty)
        .filter(
            StudentPenalty.activity_type == activity_type,
            StudentPenalty.activity_id == activity_id,
            StudentPenalty.student_id == student_id,
        )
        .first()
    )

    if calc["status"] == "on_time":
        if existing and existing.status != "cleared":
            existing.status = "cleared"
            existing.penalty_percent = 0.0
            existing.penalty_marks = 0.0
            existing.original_marks = calc["original_marks"]
            existing.final_marks = calc["original_marks"]
            existing.xp_deduction = 0
            existing.submitted_at = _as_naive_utc(submitted_at)
            existing.updated_at = now
            db.flush()
            _record_event(db, existing, "cleared", None, {"reason": "on_time_or_policy_disabled"})
        return existing

    eff_at = _as_naive_utc(submitted_at) or _as_naive_utc(policy.final_deadline) or _as_naive_utc(deadline) or now

    if existing is None:
        sp = StudentPenalty(
            activity_type=activity_type,
            activity_id=activity_id,
            student_id=student_id,
            policy_id=policy.id,
            status=calc["status"],
            deadline=_as_naive_utc(deadline),
            submitted_at=_as_naive_utc(submitted_at),
            effective_at=eff_at,
            late_minutes=calc["late_minutes"],
            periods_late=calc["periods_late"],
            penalty_percent=calc["penalty_percent"],
            original_marks=calc["original_marks"],
            penalty_marks=calc["penalty_marks"],
            final_marks=calc["final_marks"],
            max_marks=calc["max_marks"],
            xp_deduction=calc["xp_deduction"],
            excused=False,
        )
        db.add(sp)
        db.flush()
        _record_event(
            db,
            sp,
            "applied",
            None,
            {
                "status": sp.status,
                "penalty_percent": sp.penalty_percent,
                "original_marks": sp.original_marks,
                "penalty_marks": sp.penalty_marks,
                "final_marks": sp.final_marks,
                "xp_deduction": sp.xp_deduction,
            },
        )
        return sp

    # Check if anything meaningfully changed
    changed = (
        existing.status != calc["status"]
        or existing.periods_late != calc["periods_late"]
        or round(float(existing.penalty_percent or 0.0), 2) != round(float(calc["penalty_percent"]), 2)
        or round(float(existing.original_marks or 0.0), 2) != round(float(calc["original_marks"]), 2)
        or round(float(existing.penalty_marks or 0.0), 2) != round(float(calc["penalty_marks"]), 2)
        or int(existing.xp_deduction or 0) != int(calc["xp_deduction"])
    )

    existing.policy_id = policy.id
    existing.deadline = _as_naive_utc(deadline)
    existing.submitted_at = _as_naive_utc(submitted_at)
    existing.effective_at = eff_at
    existing.status = calc["status"]
    existing.late_minutes = calc["late_minutes"]
    existing.periods_late = calc["periods_late"]
    existing.penalty_percent = calc["penalty_percent"]
    existing.original_marks = calc["original_marks"]
    existing.max_marks = calc["max_marks"]

    if existing.excused:
        # Teacher excused this student: keep 0 effective deductions while retaining audit visibility.
        existing.penalty_marks = 0.0
        existing.final_marks = calc["original_marks"]
        existing.xp_deduction = 0
    else:
        existing.penalty_marks = calc["penalty_marks"]
        existing.final_marks = calc["final_marks"]
        existing.xp_deduction = calc["xp_deduction"]

    if changed and not existing.excused:
        existing.updated_at = now
        db.flush()
        _record_event(
            db,
            existing,
            "recalculated",
            None,
            {
                "status": existing.status,
                "penalty_percent": existing.penalty_percent,
                "original_marks": existing.original_marks,
                "penalty_marks": existing.penalty_marks,
                "final_marks": existing.final_marks,
                "xp_deduction": existing.xp_deduction,
            },
        )
    else:
        db.flush()
    return existing


def _is_missed_now(policy: PenaltyPolicy, deadline: Optional[datetime], now: datetime) -> bool:
    """True if the activity is definitively missed for a student who has not submitted."""
    dl = _as_naive_utc(deadline)
    if dl is None:
        return False
    grace_cutoff = dl + timedelta(minutes=int(policy.grace_minutes or 0))
    if now <= grace_cutoff:
        return False
    if not policy.allow_late_submission:
        return True
    final_dl = _as_naive_utc(policy.final_deadline)
    if final_dl is not None:
        return now > final_dl
    # When late submissions are allowed with no hard final_deadline, mark as missed once overdue
    # past grace so overdue penalties surface immediately; if the student later submits, it
    # automatically transitions from 'missed' -> 'late' on recalculation.
    return True


def sync_assignment_penalties(
    db: Session,
    assignment: Assignment,
    student_id: Optional[int] = None,
    now: Optional[datetime] = None,
) -> List[StudentPenalty]:
    now_dt = _as_naive_utc(now or datetime.utcnow())
    policy = get_policy(db, "assignment", assignment.id)
    if not policy or not policy.enabled or assignment.deadline is None:
        return []

    max_marks = round(sum(float(ap.marks or 10.0) for ap in assignment.problems), 2) or 10.0
    required_pids = {ap.problem_id for ap in assignment.problems}

    student_rows = [
        ast for ast in assignment.students
        if student_id is None or ast.student_id == student_id
    ]
    if not student_rows:
        return []

    sids = [ast.student_id for ast in student_rows]
    subs = (
        db.query(Submission)
        .filter(
            Submission.assignment_id == assignment.id,
            Submission.submission_type == "assignment",
            Submission.user_id.in_(sids),
        )
        .all()
    )
    subs_by_stu: Dict[int, List[Submission]] = {sid: [] for sid in sids}
    for s in subs:
        subs_by_stu.setdefault(s.user_id, []).append(s)

    results: List[StudentPenalty] = []
    for sid in sids:
        s_list = subs_by_stu.get(sid, [])
        if not s_list:
            if not _is_missed_now(policy, assignment.deadline, now_dt):
                continue
            calc = compute_penalty_math(
                policy=policy,
                deadline=assignment.deadline,
                submitted_at=None,
                original_marks=0.0,
                max_marks=max_marks,
                is_missed=True,
            )
            sp = _upsert_student_penalty(
                db,
                activity_type="assignment",
                activity_id=assignment.id,
                student_id=sid,
                policy=policy,
                deadline=assignment.deadline,
                submitted_at=None,
                calc=calc,
                now=now_dt,
            )
            if sp:
                results.append(sp)
            continue

        # Compute original marks = sum of best evaluated score per problem
        best_by_prob: Dict[int, float] = {}
        latest_sub_at: Optional[datetime] = None
        for s in s_list:
            if s.submitted_at:
                dt_s = _as_naive_utc(s.submitted_at)
                if latest_sub_at is None or (dt_s and dt_s > latest_sub_at):
                    latest_sub_at = dt_s
            if s.status in TERMINAL_STATUSES:
                if not required_pids or s.problem_id in required_pids:
                    sc = float(s.score or 0.0)
                    if sc > best_by_prob.get(s.problem_id, 0.0):
                        best_by_prob[s.problem_id] = sc

        orig_marks = round(sum(best_by_prob.values()), 2)
        calc = compute_penalty_math(
            policy=policy,
            deadline=assignment.deadline,
            submitted_at=latest_sub_at,
            original_marks=orig_marks,
            max_marks=max_marks,
            is_missed=False,
        )
        sp = _upsert_student_penalty(
            db,
            activity_type="assignment",
            activity_id=assignment.id,
            student_id=sid,
            policy=policy,
            deadline=assignment.deadline,
            submitted_at=latest_sub_at,
            calc=calc,
            now=now_dt,
        )
        if sp:
            results.append(sp)

    return results


def sync_practical_penalties(
    db: Session,
    practical: AcademicPractical,
    student_id: Optional[int] = None,
    now: Optional[datetime] = None,
) -> List[StudentPenalty]:
    now_dt = _as_naive_utc(now or datetime.utcnow())
    policy = get_policy(db, "practical", practical.id)
    if not policy or not policy.enabled or practical.deadline is None:
        return []

    max_marks = round(float(practical.max_marks or 10.0), 2)
    records = [
        ps for ps in practical.students
        if student_id is None or ps.student_id == student_id
    ]
    results: List[StudentPenalty] = []
    for ps in records:
        if ps.submitted_at is None:
            if not _is_missed_now(policy, practical.deadline, now_dt):
                continue
            calc = compute_penalty_math(
                policy=policy,
                deadline=practical.deadline,
                submitted_at=None,
                original_marks=0.0,
                max_marks=max_marks,
                is_missed=True,
            )
            sp = _upsert_student_penalty(
                db,
                activity_type="practical",
                activity_id=practical.id,
                student_id=ps.student_id,
                policy=policy,
                deadline=practical.deadline,
                submitted_at=None,
                calc=calc,
                now=now_dt,
            )
        else:
            orig_marks = round(float(ps.marks_obtained or 0.0), 2)
            calc = compute_penalty_math(
                policy=policy,
                deadline=practical.deadline,
                submitted_at=ps.submitted_at,
                original_marks=orig_marks,
                max_marks=max_marks,
                is_missed=False,
            )
            sp = _upsert_student_penalty(
                db,
                activity_type="practical",
                activity_id=practical.id,
                student_id=ps.student_id,
                policy=policy,
                deadline=practical.deadline,
                submitted_at=ps.submitted_at,
                calc=calc,
                now=now_dt,
            )
        if sp:
            results.append(sp)
    return results


def sync_coding_test_penalties(
    db: Session,
    test: CodingTest,
    student_id: Optional[int] = None,
    now: Optional[datetime] = None,
) -> List[StudentPenalty]:
    now_dt = _as_naive_utc(now or datetime.utcnow())
    policy = get_policy(db, "coding_test", test.id)
    if not policy or not policy.enabled or test.end_time is None:
        return []

    max_marks = round(sum(float(ctp.marks or 10.0) for ctp in test.problems), 2) or 10.0

    if student_id is not None:
        student_ids = [student_id]
    else:
        student_ids = [
            uid for (uid,) in db.query(User.id).filter(User.role == "student", User.is_active.is_(True)).all()
        ]

    cts_map = {
        r.student_id: r
        for r in db.query(CodingTestStudent)
        .filter(CodingTestStudent.coding_test_id == test.id, CodingTestStudent.student_id.in_(student_ids))
        .all()
    } if student_ids else {}

    # Fallback latest submission timestamp per student in this test
    sub_times = dict(
        db.query(Submission.user_id, func.max(Submission.submitted_at))
        .filter(
            Submission.coding_test_id == test.id,
            Submission.submission_type == "coding_test",
            Submission.user_id.in_(student_ids),
        )
        .group_by(Submission.user_id)
        .all()
    ) if student_ids else {}

    results: List[StudentPenalty] = []
    for sid in student_ids:
        cts = cts_map.get(sid)
        sub_at = (cts.submitted_at if cts and cts.submitted_at else sub_times.get(sid))
        if sub_at is None:
            if not _is_missed_now(policy, test.end_time, now_dt):
                continue
            calc = compute_penalty_math(
                policy=policy,
                deadline=test.end_time,
                submitted_at=None,
                original_marks=0.0,
                max_marks=max_marks,
                is_missed=True,
            )
            sp = _upsert_student_penalty(
                db,
                activity_type="coding_test",
                activity_id=test.id,
                student_id=sid,
                policy=policy,
                deadline=test.end_time,
                submitted_at=None,
                calc=calc,
                now=now_dt,
            )
        else:
            orig_marks = round(float(cts.score or 0.0), 2) if cts else 0.0
            calc = compute_penalty_math(
                policy=policy,
                deadline=test.end_time,
                submitted_at=sub_at,
                original_marks=orig_marks,
                max_marks=max_marks,
                is_missed=False,
            )
            sp = _upsert_student_penalty(
                db,
                activity_type="coding_test",
                activity_id=test.id,
                student_id=sid,
                policy=policy,
                deadline=test.end_time,
                submitted_at=sub_at,
                calc=calc,
                now=now_dt,
            )
        if sp:
            results.append(sp)
    return results


def sync_activity_penalties(
    db: Session,
    activity_type: str,
    activity_id: int,
    student_id: Optional[int] = None,
    now: Optional[datetime] = None,
) -> List[StudentPenalty]:
    if activity_type == "assignment":
        obj = db.query(Assignment).filter(Assignment.id == activity_id, Assignment.archived_at.is_(None)).first()
        return sync_assignment_penalties(db, obj, student_id=student_id, now=now) if obj else []
    if activity_type == "practical":
        obj = db.query(AcademicPractical).filter(AcademicPractical.id == activity_id, AcademicPractical.archived_at.is_(None)).first()
        return sync_practical_penalties(db, obj, student_id=student_id, now=now) if obj else []
    if activity_type == "coding_test":
        obj = db.query(CodingTest).filter(CodingTest.id == activity_id, CodingTest.archived_at.is_(None)).first()
        return sync_coding_test_penalties(db, obj, student_id=student_id, now=now) if obj else []
    return []


def sync_all_overdue_penalties(
    db: Session,
    student_id: Optional[int] = None,
    now: Optional[datetime] = None,
) -> int:
    """
    Sweep all enabled penalty policies and synchronize overdue/late/missed penalties.
    Idempotent: safe to call repeatedly from the worker loop or API endpoints.
    """
    now_dt = _as_naive_utc(now or datetime.utcnow())
    enabled_policies = db.query(PenaltyPolicy).filter(PenaltyPolicy.enabled.is_(True)).all()
    if not enabled_policies:
        return 0

    count = 0
    for pol in enabled_policies:
        rows = sync_activity_penalties(
            db,
            pol.activity_type,
            pol.activity_id,
            student_id=student_id,
            now=now_dt,
        )
        count += len(rows)
    db.flush()
    return count


def excuse_penalty(
    db: Session,
    penalty: StudentPenalty,
    actor_id: int,
    reason: Optional[str] = None,
) -> StudentPenalty:
    now = datetime.utcnow()
    penalty.excused = True
    penalty.excused_by = actor_id
    penalty.excused_at = now
    penalty.excuse_reason = (reason or "").strip()[:255] or "Excused by instructor"
    penalty.penalty_marks = 0.0
    penalty.final_marks = penalty.original_marks
    penalty.xp_deduction = 0
    penalty.updated_at = now
    db.flush()
    _record_event(
        db,
        penalty,
        "excused",
        actor_id,
        {"reason": penalty.excuse_reason, "restored_marks": penalty.final_marks},
    )
    return penalty


def unexcuse_penalty(
    db: Session,
    penalty: StudentPenalty,
    actor_id: int,
) -> StudentPenalty:
    now = datetime.utcnow()
    penalty.excused = False
    penalty.excused_by = None
    penalty.excused_at = None
    penalty.excuse_reason = None
    penalty.updated_at = now
    db.flush()
    _record_event(db, penalty, "unexcused", actor_id, {})
    # Immediately recompute using the current policy
    sync_activity_penalties(db, penalty.activity_type, penalty.activity_id, student_id=penalty.student_id, now=now)
    db.flush()
    return penalty


def get_student_xp_penalty_total(db: Session, student_id: int) -> int:
    """Total active (non-excused, non-cleared) XP deductions for one student."""
    val = (
        db.query(func.coalesce(func.sum(StudentPenalty.xp_deduction), 0))
        .filter(
            StudentPenalty.student_id == student_id,
            StudentPenalty.excused.is_(False),
            StudentPenalty.status.in_(("late", "missed")),
        )
        .scalar()
    )
    return int(val or 0)


def get_xp_penalties_by_student(db: Session, student_ids: Optional[List[int]] = None) -> Dict[int, int]:
    """Batch version of get_student_xp_penalty_total for leaderboard & class analytics."""
    q = (
        db.query(StudentPenalty.student_id, func.coalesce(func.sum(StudentPenalty.xp_deduction), 0))
        .filter(
            StudentPenalty.excused.is_(False),
            StudentPenalty.status.in_(("late", "missed")),
        )
    )
    if student_ids is not None:
        if not student_ids:
            return {}
        q = q.filter(StudentPenalty.student_id.in_(student_ids))
    return {int(sid): int(total or 0) for sid, total in q.group_by(StudentPenalty.student_id).all()}


def resolve_activity_titles(db: Session, penalties: List[StudentPenalty]) -> Dict[Tuple[str, int], str]:
    """Batch-load activity titles for a list of StudentPenalty rows."""
    a_ids = {p.activity_id for p in penalties if p.activity_type == "assignment"}
    p_ids = {p.activity_id for p in penalties if p.activity_type == "practical"}
    t_ids = {p.activity_id for p in penalties if p.activity_type == "coding_test"}
    titles: Dict[Tuple[str, int], str] = {}
    if a_ids:
        for aid, title in db.query(Assignment.id, Assignment.title).filter(Assignment.id.in_(a_ids)).all():
            titles[("assignment", aid)] = title
    if p_ids:
        for pid, num, title in (
            db.query(AcademicPractical.id, AcademicPractical.practical_number, AcademicPractical.title)
            .filter(AcademicPractical.id.in_(p_ids))
            .all()
        ):
            titles[("practical", pid)] = f"Practical #{num}: {title}"
    if t_ids:
        for tid, title in db.query(CodingTest.id, CodingTest.title).filter(CodingTest.id.in_(t_ids)).all():
            titles[("coding_test", tid)] = title
    return titles


def serialize_student_penalty(
    sp: StudentPenalty,
    *,
    activity_title: Optional[str] = None,
    student_name: Optional[str] = None,
    student_email: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "id": sp.id,
        "activity_type": sp.activity_type,
        "activity_id": sp.activity_id,
        "activity_title": activity_title or f"{sp.activity_type.replace('_', ' ').title()} #{sp.activity_id}",
        "student_id": sp.student_id,
        "student_name": student_name,
        "student_email": student_email,
        "status": sp.status,
        "deadline": sp.deadline,
        "submitted_at": sp.submitted_at,
        "effective_at": sp.effective_at,
        "late_minutes": int(sp.late_minutes or 0),
        "periods_late": int(sp.periods_late or 0),
        "penalty_percent": round(float(sp.penalty_percent or 0.0), 2),
        "original_marks": round(float(sp.original_marks or 0.0), 2) if sp.original_marks is not None else None,
        "penalty_marks": round(float(sp.penalty_marks or 0.0), 2),
        "final_marks": round(float(sp.final_marks or 0.0), 2) if sp.final_marks is not None else None,
        "max_marks": round(float(sp.max_marks or 0.0), 2) if sp.max_marks is not None else None,
        "xp_deduction": int(sp.xp_deduction or 0),
        "excused": bool(sp.excused),
        "excused_by": sp.excused_by,
        "excused_at": sp.excused_at,
        "excuse_reason": sp.excuse_reason,
        "first_applied_at": sp.first_applied_at,
        "updated_at": sp.updated_at,
    }
