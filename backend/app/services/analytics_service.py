"""Performance Analytics Service (Phases 2 & 3).

Single source of truth for:
- Student Performance Analytics (weekly/monthly progress, XP growth, activity heatmap,
  submission breakdown, topic performance, accuracy, streaks, deadline penalties, period improvement)
- Individual Student Analysis for Teachers (same rich analytics + strengths/weaknesses + activity records)
- Overall Class Performance Analytics (class averages, completion rates, XP distribution,
  weekly/monthly class trends, student comparison, pending/overdue activities, students needing attention)

Designed to scale cleanly across hundreds or thousands of students using batched SQL queries
instead of N+1 per-student database round-trips.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.grading.comparison import STATUS_ACCEPTED, TERMINAL_STATUSES
from app.models import (
    AcademicPractical,
    AcademicPracticalStudent,
    Assignment,
    AssignmentProblem,
    AssignmentStudent,
    CodingTest,
    CodingTestProblem,
    CodingTestStudent,
    Course,
    CourseMembership,
    Problem,
    StudentPenalty,
    Submission,
    User,
)
from app.services.courses import (
    compute_course_xp_and_leaderboard,
    get_course_activity_ids,
    get_course_student_ids,
)
from app.services.roll_numbers import get_student_roll_map, roll_number_sort_key
from app.services.penalties import (
    get_student_xp_penalty_total,
    get_xp_penalties_by_student,
    resolve_activity_titles,
    serialize_student_penalty,
    sync_all_overdue_penalties,
)

COMPLETED_TEST_STATUSES = ("submitted", "completed")
COMPLETED_PRACTICAL_STATUSES = ("Submitted", "Evaluated", "Late Submission")
XP_PER_PROBLEM = 10.0


def _as_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def parse_date_window(
    period: str = "monthly",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> Tuple[datetime, datetime, str]:
    """
    Resolve period ('weekly' | 'monthly' | 'custom') into (start_dt, end_dt, normalized_period).
    Defaults:
      - weekly: last 8 weeks (56 days)
      - monthly: last 6 months (~180 days)
      - custom: explicit start_date..end_date (fallback last 30 days)
    """
    now = datetime.utcnow()
    norm = (period or "monthly").strip().lower()
    if norm not in ("weekly", "monthly", "custom"):
        norm = "monthly"

    dt_end = now
    if end_date and end_date.strip():
        try:
            raw_e = end_date.strip().replace("Z", "")
            parsed = datetime.fromisoformat(raw_e)
            parsed = _as_naive_utc(parsed) or now
            if len(raw_e) <= 10:
                parsed = parsed + timedelta(days=1) - timedelta(microseconds=1)
            dt_end = parsed
        except ValueError:
            dt_end = now

    dt_start: Optional[datetime] = None
    if start_date and start_date.strip():
        try:
            raw_s = start_date.strip().replace("Z", "")
            dt_start = _as_naive_utc(datetime.fromisoformat(raw_s))
        except ValueError:
            dt_start = None

    if dt_start is None:
        if norm == "weekly":
            dt_start = dt_end - timedelta(days=56)
        elif norm == "custom":
            dt_start = dt_end - timedelta(days=30)
        else:
            dt_start = dt_end - timedelta(days=180)

    if dt_start > dt_end:
        dt_start, dt_end = dt_end - timedelta(days=30), dt_end

    return dt_start, dt_end, norm


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def _compute_streaks(active_dates: List[date], today: date) -> Tuple[int, int]:
    """Compute (current_streak_days, longest_streak_days) from sorted unique activity dates."""
    if not active_dates:
        return 0, 0
    unique_sorted = sorted(set(active_dates))
    longest = 1
    run = 1
    for i in range(1, len(unique_sorted)):
        if (unique_sorted[i] - unique_sorted[i - 1]).days == 1:
            run += 1
            if run > longest:
                longest = run
        else:
            run = 1

    # Current streak counts backwards from today or yesterday
    date_set = set(unique_sorted)
    cursor = today if today in date_set else (today - timedelta(days=1) if (today - timedelta(days=1)) in date_set else None)
    current = 0
    while cursor is not None and cursor in date_set:
        current += 1
        cursor = cursor - timedelta(days=1)
    return current, longest


def _compute_batch_xp(
    db: Session,
    student_ids: List[int],
    all_subs: Optional[List[Submission]] = None,
    all_cts: Optional[List[CodingTestStudent]] = None,
) -> Dict[int, Dict[str, Any]]:
    """
    Batch-compute XP, xp_deducted, problems_solved, tests_completed for many students in O(N) queries.
    Matches `compute_student_xp_and_stats` semantics exactly.
    """
    if not student_ids:
        return {}
    sid_set = set(student_ids)

    if all_subs is None:
        all_subs = (
            db.query(Submission)
            .filter(
                Submission.user_id.in_(student_ids),
                Submission.status.in_(TERMINAL_STATUSES),
            )
            .all()
        )
    if all_cts is None:
        all_cts = (
            db.query(CodingTestStudent)
            .filter(
                CodingTestStudent.student_id.in_(student_ids),
                CodingTestStudent.status.in_(COMPLETED_TEST_STATUSES),
            )
            .all()
        )

    xp_penalties = get_xp_penalties_by_student(db, student_ids)

    subs_by_stu: Dict[int, List[Submission]] = defaultdict(list)
    for s in all_subs:
        if s.user_id in sid_set and s.status in TERMINAL_STATUSES:
            subs_by_stu[s.user_id].append(s)

    cts_by_stu: Dict[int, List[CodingTestStudent]] = defaultdict(list)
    for c in all_cts:
        if c.student_id in sid_set and c.status in COMPLETED_TEST_STATUSES:
            cts_by_stu[c.student_id].append(c)

    out: Dict[int, Dict[str, Any]] = {}
    for sid in student_ids:
        best_practice_ratio: Dict[int, float] = {}
        best_test_score_by_prob: Dict[Tuple[int, int], float] = {}
        solved_problems: set[int] = set()

        for s in subs_by_stu.get(sid, []):
            if s.status == STATUS_ACCEPTED:
                solved_problems.add(s.problem_id)
            if s.submission_type == "coding_test" and s.coding_test_id:
                key = (s.coding_test_id, s.problem_id)
                val = float(s.score or 0.0)
                if val > best_test_score_by_prob.get(key, 0.0):
                    best_test_score_by_prob[key] = val
            else:
                if s.total_count and s.total_count > 0 and s.passed_count and s.passed_count > 0:
                    ratio = min(1.0, float(s.passed_count) / float(s.total_count))
                elif s.status == STATUS_ACCEPTED:
                    ratio = 1.0
                else:
                    ratio = 0.0
                if ratio > best_practice_ratio.get(s.problem_id, 0.0):
                    best_practice_ratio[s.problem_id] = ratio

        practice_xp = sum(XP_PER_PROBLEM * r for r in best_practice_ratio.values())
        eval_score_per_test: Dict[int, float] = defaultdict(float)
        for (tid, _pid), sc in best_test_score_by_prob.items():
            eval_score_per_test[tid] += sc

        awarded_test_xp_by_test: Dict[int, float] = dict(eval_score_per_test)
        completed_rows = cts_by_stu.get(sid, [])
        for cts in completed_rows:
            if getattr(cts, "xp_awarded", False):
                amt = float(getattr(cts, "xp_awarded_amount", 10) or 10)
                awarded_test_xp_by_test[cts.coding_test_id] = max(
                    awarded_test_xp_by_test.get(cts.coding_test_id, 0.0),
                    amt,
                )

        gross_xp = int(round(practice_xp + sum(awarded_test_xp_by_test.values())))
        xp_ded = int(xp_penalties.get(sid, 0))
        net_xp = max(0, gross_xp - xp_ded)
        out[sid] = {
            "gross_xp": gross_xp,
            "xp_deducted": xp_ded,
            "xp": net_xp,
            "problems_solved": len(solved_problems),
            "tests_completed": len({c.coding_test_id for c in completed_rows}),
        }
    return out


def build_student_analytics(
    db: Session,
    student: User,
    *,
    period: str = "monthly",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    include_activity_records: bool = False,
    course_id: Optional[int] = None,
    activity_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Full performance analytics payload for one student (optionally scoped strictly to one course)."""
    sync_all_overdue_penalties(db, student_id=student.id)
    db.commit()

    dt_start, dt_end, norm_period = parse_date_window(period, start_date, end_date)
    window_days = max(1, (dt_end - dt_start).days)
    prev_start = dt_start - timedelta(days=window_days)
    prev_end = dt_start
    now = datetime.utcnow()
    today = now.date()

    course_obj: Optional[Course] = None
    course_acts: Optional[Dict[str, set]] = None
    if course_id is not None:
        course_obj = db.query(Course).filter(Course.id == course_id).first()
        course_acts = get_course_activity_ids(db, course_id)

    # Load student's submissions + problem metadata in 2 queries
    all_subs = (
        db.query(Submission)
        .filter(Submission.user_id == student.id)
        .order_by(Submission.submitted_at.asc(), Submission.id.asc())
        .all()
    )
    if course_acts is not None:
        all_subs = [
            s for s in all_subs
            if (
                (s.submission_type == "assignment" and s.assignment_id in course_acts["assignment"])
                or (s.submission_type == "practical" and s.practical_id in course_acts["practical"])
                or (s.submission_type == "coding_test" and s.coding_test_id in course_acts["coding_test"])
                or (s.submission_type == "practice" and s.problem_id in course_acts["problem"])
            )
        ]
    prob_ids = {s.problem_id for s in all_subs}
    probs_map: Dict[int, Problem] = (
        {p.id: p for p in db.query(Problem).filter(Problem.id.in_(prob_ids)).all()}
        if prob_ids
        else {}
    )

    # Filter submissions inside selected window
    window_subs = [
        s for s in all_subs
        if s.submitted_at and dt_start <= _as_naive_utc(s.submitted_at) <= dt_end
    ]
    prev_subs = [
        s for s in all_subs
        if s.submitted_at and prev_start <= _as_naive_utc(s.submitted_at) < prev_end
    ]

    # Assignments, Practicals, Coding Tests for this student
    my_asgn_q = (
        db.query(AssignmentStudent, Assignment)
        .join(Assignment, Assignment.id == AssignmentStudent.assignment_id)
        .filter(AssignmentStudent.student_id == student.id, Assignment.archived_at.is_(None))
    )
    if course_acts is not None:
        if course_acts["assignment"]:
            my_asgn_q = my_asgn_q.filter(Assignment.id.in_(course_acts["assignment"]))
        else:
            my_asgn_q = my_asgn_q.filter(Assignment.id == -1)
    my_asgn_rows = my_asgn_q.all()
    asgn_ids = [a.id for _, a in my_asgn_rows]
    asgn_probs_map: Dict[int, List[AssignmentProblem]] = defaultdict(list)
    if asgn_ids:
        for ap in db.query(AssignmentProblem).filter(AssignmentProblem.assignment_id.in_(asgn_ids)).all():
            asgn_probs_map[ap.assignment_id].append(ap)

    my_prac_q = (
        db.query(AcademicPracticalStudent, AcademicPractical)
        .join(AcademicPractical, AcademicPractical.id == AcademicPracticalStudent.practical_id)
        .filter(AcademicPracticalStudent.student_id == student.id, AcademicPractical.archived_at.is_(None))
    )
    if course_acts is not None:
        if course_acts["practical"]:
            my_prac_q = my_prac_q.filter(AcademicPractical.id.in_(course_acts["practical"]))
        else:
            my_prac_q = my_prac_q.filter(AcademicPractical.id == -1)
    my_prac_rows = my_prac_q.all()

    test_q = db.query(CodingTest).filter(CodingTest.archived_at.is_(None))
    if course_acts is not None:
        if course_acts["coding_test"]:
            test_q = test_q.filter(CodingTest.id.in_(course_acts["coding_test"]))
        else:
            test_q = test_q.filter(CodingTest.id == -1)
    all_tests = test_q.all()
    test_ids = [t.id for t in all_tests]
    test_probs_map: Dict[int, List[CodingTestProblem]] = defaultdict(list)
    if test_ids:
        for ctp in db.query(CodingTestProblem).filter(CodingTestProblem.coding_test_id.in_(test_ids)).all():
            test_probs_map[ctp.coding_test_id].append(ctp)

    my_cts_q = db.query(CodingTestStudent).filter(CodingTestStudent.student_id == student.id)
    if course_acts is not None:
        if course_acts["coding_test"]:
            my_cts_q = my_cts_q.filter(CodingTestStudent.coding_test_id.in_(course_acts["coding_test"]))
        else:
            my_cts_q = my_cts_q.filter(CodingTestStudent.coding_test_id == -1)
    my_cts_rows = my_cts_q.all()
    cts_by_tid = {r.coding_test_id: r for r in my_cts_rows}

    # Respect explicit coding test assignments: restricted tests count ONLY for assigned students.
    all_tests = [
        t for t in all_tests
        if not getattr(t, "is_restricted_assignment", False) or t.id in cts_by_tid
    ]
    roll_info = get_student_roll_map(db, [student.id], course_id=course_id).get(student.id, {})

    # Penalties for this student
    penalties = (
        db.query(StudentPenalty)
        .filter(StudentPenalty.student_id == student.id, StudentPenalty.status != "cleared")
        .order_by(desc(StudentPenalty.updated_at), desc(StudentPenalty.id))
        .all()
    )
    if course_acts is not None:
        penalties = [
            p for p in penalties
            if (
                (p.activity_type == "assignment" and p.activity_id in course_acts["assignment"])
                or (p.activity_type == "practical" and p.activity_id in course_acts["practical"])
                or (p.activity_type == "coding_test" and p.activity_id in course_acts["coding_test"])
            )
        ]
    pen_map: Dict[Tuple[str, int], StudentPenalty] = {
        (p.activity_type, p.activity_id): p for p in penalties
    }
    pen_titles = resolve_activity_titles(db, penalties)

    course_rank: Optional[int] = None
    course_total_students: Optional[int] = None
    if course_id is not None:
        lb = compute_course_xp_and_leaderboard(db, course_id, period="overall", show_email=False)
        course_total_students = len(lb)
        my_row = next((r for r in lb if r["user_id"] == student.id), None)
        if my_row:
            course_rank = my_row["rank"]
            xp_info = {
                "gross_xp": my_row["gross_xp"],
                "xp_deducted": my_row["xp_deducted"],
                "xp": my_row["xp"],
                "problems_solved": my_row["problems_solved"],
                "tests_completed": my_row["tests_completed"],
            }
        else:
            xp_info = {"gross_xp": 0, "xp_deducted": 0, "xp": 0, "problems_solved": 0, "tests_completed": 0}
    else:
        xp_info = _compute_batch_xp(db, [student.id], all_subs=all_subs, all_cts=my_cts_rows).get(
            student.id, {"gross_xp": 0, "xp_deducted": 0, "xp": 0, "problems_solved": 0, "tests_completed": 0}
        )

    # Assignment completion & marks
    subs_by_asgn: Dict[int, List[Submission]] = defaultdict(list)
    for s in all_subs:
        if s.submission_type == "assignment" and s.assignment_id:
            subs_by_asgn[s.assignment_id].append(s)

    completed_assignments = 0
    late_submissions_count = 0
    missed_deadlines_count = 0
    marks_pcts: List[float] = []
    assignment_records: List[Dict[str, Any]] = []

    for ast, asgn in my_asgn_rows:
        aps = asgn_probs_map.get(asgn.id, [])
        req_pids = {ap.problem_id for ap in aps}
        max_m = round(sum(float(ap.marks or 10.0) for ap in aps), 2) or 10.0
        a_subs = subs_by_asgn.get(asgn.id, [])
        sub_pids = {s.problem_id for s in a_subs if not req_pids or s.problem_id in req_pids}
        is_completed = (len(req_pids) > 0 and len(sub_pids) >= len(req_pids)) or (len(req_pids) == 0 and len(a_subs) > 0)
        if is_completed:
            completed_assignments += 1

        best_by_p: Dict[int, float] = {}
        latest_at: Optional[datetime] = None
        for s in a_subs:
            if s.submitted_at:
                dt_s = _as_naive_utc(s.submitted_at)
                if latest_at is None or (dt_s and dt_s > latest_at):
                    latest_at = dt_s
            if s.status in TERMINAL_STATUSES:
                sc = float(s.score or 0.0)
                if sc > best_by_p.get(s.problem_id, 0.0):
                    best_by_p[s.problem_id] = sc

        orig_m = round(sum(best_by_p.values()), 2)
        sp = pen_map.get(("assignment", asgn.id))
        pen_m = round(float(sp.penalty_marks or 0.0), 2) if (sp and not sp.excused) else 0.0
        final_m = round(float(sp.final_marks), 2) if (sp and not sp.excused and sp.final_marks is not None) else orig_m

        is_late = bool(asgn.deadline and latest_at and latest_at > _as_naive_utc(asgn.deadline))
        is_missed = bool(asgn.deadline and not a_subs and now > _as_naive_utc(asgn.deadline))
        if is_late:
            late_submissions_count += 1
        if is_missed:
            missed_deadlines_count += 1
        if is_completed or is_missed:
            marks_pcts.append(round((final_m / max_m) * 100.0, 2) if max_m > 0 else 0.0)

        if include_activity_records:
            assignment_records.append(
                {
                    "id": asgn.id,
                    "title": asgn.title,
                    "deadline": asgn.deadline,
                    "submitted_at": latest_at,
                    "status": "Missed" if is_missed else ("Late" if is_late else ("Completed" if is_completed else ("In Progress" if a_subs else "Pending"))),
                    "original_marks": orig_m,
                    "penalty_marks": pen_m,
                    "final_marks": final_m,
                    "max_marks": max_m,
                    "xp_deduction": int(sp.xp_deduction or 0) if (sp and not sp.excused) else 0,
                    "excused": bool(sp.excused) if sp else False,
                }
            )

    # Practical completion & marks
    completed_practicals = 0
    practical_records: List[Dict[str, Any]] = []
    for ps, prac in my_prac_rows:
        max_m = round(float(prac.max_marks or 10.0), 2)
        st = ps.status or "Not Started"
        is_comp = st in COMPLETED_PRACTICAL_STATUSES
        if is_comp:
            completed_practicals += 1
        orig_m = round(float(ps.marks_obtained or 0.0), 2) if ps.marks_obtained is not None else 0.0
        sp = pen_map.get(("practical", prac.id))
        pen_m = round(float(sp.penalty_marks or 0.0), 2) if (sp and not sp.excused) else 0.0
        final_m = round(float(sp.final_marks), 2) if (sp and not sp.excused and sp.final_marks is not None) else orig_m

        is_late = st == "Late Submission" or bool(prac.deadline and ps.submitted_at and _as_naive_utc(ps.submitted_at) > _as_naive_utc(prac.deadline))
        is_missed = bool(prac.deadline and ps.submitted_at is None and now > _as_naive_utc(prac.deadline))
        if is_late:
            late_submissions_count += 1
        if is_missed:
            missed_deadlines_count += 1
        if ps.marks_obtained is not None or is_missed:
            marks_pcts.append(round((final_m / max_m) * 100.0, 2) if max_m > 0 else 0.0)

        if include_activity_records:
            practical_records.append(
                {
                    "id": prac.id,
                    "practical_number": prac.practical_number,
                    "title": prac.title,
                    "subject_name": prac.subject_name,
                    "deadline": prac.deadline,
                    "submitted_at": ps.submitted_at,
                    "status": "Missed" if is_missed else st,
                    "original_marks": orig_m,
                    "penalty_marks": pen_m,
                    "final_marks": final_m,
                    "max_marks": max_m,
                    "xp_deduction": int(sp.xp_deduction or 0) if (sp and not sp.excused) else 0,
                    "excused": bool(sp.excused) if sp else False,
                }
            )

    # Coding tests
    completed_tests = 0
    coding_test_records: List[Dict[str, Any]] = []
    for t in all_tests:
        cts = cts_by_tid.get(t.id)
        max_m = round(sum(float(ctp.marks or 10.0) for ctp in test_probs_map.get(t.id, [])), 2) or 10.0
        is_comp = bool(cts and cts.status in COMPLETED_TEST_STATUSES)
        if is_comp:
            completed_tests += 1
        orig_m = round(float(cts.score or 0.0), 2) if cts and cts.score is not None else 0.0
        sp = pen_map.get(("coding_test", t.id))
        pen_m = round(float(sp.penalty_marks or 0.0), 2) if (sp and not sp.excused) else 0.0
        final_m = round(float(sp.final_marks), 2) if (sp and not sp.excused and sp.final_marks is not None) else orig_m

        is_missed = bool(t.end_time and not cts and now > _as_naive_utc(t.end_time))
        is_late = bool(sp and sp.status == "late")
        if is_late:
            late_submissions_count += 1
        if is_missed:
            missed_deadlines_count += 1
        if is_comp or is_missed:
            marks_pcts.append(round((final_m / max_m) * 100.0, 2) if max_m > 0 else 0.0)

        if include_activity_records:
            coding_test_records.append(
                {
                    "id": t.id,
                    "title": t.title,
                    "end_time": t.end_time,
                    "submitted_at": cts.submitted_at if cts else None,
                    "status": "Missed" if is_missed else (cts.status if cts else "Not Started"),
                    "original_marks": orig_m,
                    "penalty_marks": pen_m,
                    "final_marks": final_m,
                    "max_marks": max_m,
                    "xp_awarded": int(cts.xp_awarded_amount or 0) if cts and cts.xp_awarded else 0,
                    "xp_deduction": int(sp.xp_deduction or 0) if (sp and not sp.excused) else 0,
                    "excused": bool(sp.excused) if sp else False,
                }
            )

    # Weekly & Monthly Progress Series (from window_subs)
    weekly_buckets: Dict[str, Dict[str, Any]] = {}
    cursor_w = _week_start(dt_start.date())
    end_w = _week_start(dt_end.date())
    while cursor_w <= end_w:
        key = cursor_w.isoformat()
        weekly_buckets[key] = {
            "week_start": key,
            "label": cursor_w.strftime("%b %d"),
            "submissions": 0,
            "accepted": 0,
            "solved_pids": set(),
            "scores": [],
        }
        cursor_w += timedelta(days=7)

    monthly_buckets: Dict[str, Dict[str, Any]] = {}
    ym_cur = date(dt_start.year, dt_start.month, 1)
    ym_end = date(dt_end.year, dt_end.month, 1)
    while ym_cur <= ym_end:
        mk = _month_key(ym_cur)
        monthly_buckets[mk] = {
            "month": mk,
            "label": ym_cur.strftime("%b %Y"),
            "submissions": 0,
            "accepted": 0,
            "solved_pids": set(),
            "scores": [],
        }
        if ym_cur.month == 12:
            ym_cur = date(ym_cur.year + 1, 1, 1)
        else:
            ym_cur = date(ym_cur.year, ym_cur.month + 1, 1)

    heatmap_counts: Dict[str, Dict[str, int]] = defaultdict(lambda: {"submissions": 0, "accepted": 0})
    status_breakdown: Dict[str, int] = defaultdict(int)
    topic_stats: Dict[str, Dict[str, Any]] = defaultdict(
        lambda: {"attempted": set(), "solved": set(), "submissions": 0, "accepted": 0, "scores": []}
    )

    # Track daily XP earned from first-time best problem progress inside window
    daily_xp_gain: Dict[str, float] = defaultdict(float)
    running_best_ratio: Dict[int, float] = {}
    for s in all_subs:
        if not s.submitted_at:
            continue
        dt_s = _as_naive_utc(s.submitted_at)
        d_str = dt_s.date().isoformat()
        # XP incremental tracking across all time so cumulative curve is accurate
        if s.status in TERMINAL_STATUSES:
            if s.submission_type != "coding_test":
                if s.total_count and s.total_count > 0 and s.passed_count and s.passed_count > 0:
                    ratio = min(1.0, float(s.passed_count) / float(s.total_count))
                elif s.status == STATUS_ACCEPTED:
                    ratio = 1.0
                else:
                    ratio = 0.0
                prev_r = running_best_ratio.get(s.problem_id, 0.0)
                if ratio > prev_r:
                    daily_xp_gain[d_str] += XP_PER_PROBLEM * (ratio - prev_r)
                    running_best_ratio[s.problem_id] = ratio

        if not (dt_start <= dt_s <= dt_end):
            continue

        wk = _week_start(dt_s.date()).isoformat()
        if wk in weekly_buckets:
            weekly_buckets[wk]["submissions"] += 1
            if s.status == STATUS_ACCEPTED:
                weekly_buckets[wk]["accepted"] += 1
                weekly_buckets[wk]["solved_pids"].add(s.problem_id)
            if s.status in TERMINAL_STATUSES:
                weekly_buckets[wk]["scores"].append(float(s.score or 0.0))

        mk = _month_key(dt_s.date())
        if mk in monthly_buckets:
            monthly_buckets[mk]["submissions"] += 1
            if s.status == STATUS_ACCEPTED:
                monthly_buckets[mk]["accepted"] += 1
                monthly_buckets[mk]["solved_pids"].add(s.problem_id)
            if s.status in TERMINAL_STATUSES:
                monthly_buckets[mk]["scores"].append(float(s.score or 0.0))

        heatmap_counts[d_str]["submissions"] += 1
        if s.status == STATUS_ACCEPTED:
            heatmap_counts[d_str]["accepted"] += 1

        status_breakdown[s.status] += 1

        prob = probs_map.get(s.problem_id)
        topic = (prob.topic if prob and prob.topic else "General").strip()
        ts = topic_stats[topic]
        ts["attempted"].add(s.problem_id)
        ts["submissions"] += 1
        if s.status == STATUS_ACCEPTED:
            ts["solved"].add(s.problem_id)
            ts["accepted"] += 1
        if s.status in TERMINAL_STATUSES:
            ts["scores"].append(float(s.score or 0.0))

    # Add coding test XP awards to daily XP
    for cts in my_cts_rows:
        if cts.xp_awarded and (cts.xp_awarded_at or cts.submitted_at):
            d_str = _as_naive_utc(cts.xp_awarded_at or cts.submitted_at).date().isoformat()
            daily_xp_gain[d_str] += float(cts.xp_awarded_amount or 10)

    # Subtract active penalty XP on effective_at date
    for sp in penalties:
        if not sp.excused and sp.xp_deduction and sp.effective_at:
            d_str = _as_naive_utc(sp.effective_at).date().isoformat()
            daily_xp_gain[d_str] -= float(sp.xp_deduction)

    weekly_progress = [
        {
            "week_start": b["week_start"],
            "label": b["label"],
            "submissions": b["submissions"],
            "accepted": b["accepted"],
            "problems_solved": len(b["solved_pids"]),
            "accuracy": round((b["accepted"] / b["submissions"]) * 100.0, 1) if b["submissions"] else 0.0,
            "avg_score": round(sum(b["scores"]) / len(b["scores"]), 2) if b["scores"] else 0.0,
        }
        for b in weekly_buckets.values()
    ]

    monthly_progress = [
        {
            "month": b["month"],
            "label": b["label"],
            "submissions": b["submissions"],
            "accepted": b["accepted"],
            "problems_solved": len(b["solved_pids"]),
            "accuracy": round((b["accepted"] / b["submissions"]) * 100.0, 1) if b["submissions"] else 0.0,
            "avg_score": round(sum(b["scores"]) / len(b["scores"]), 2) if b["scores"] else 0.0,
        }
        for b in monthly_buckets.values()
    ]

    # Build XP growth series across the window
    xp_before_window = sum(
        val for d_str, val in daily_xp_gain.items() if d_str < dt_start.date().isoformat()
    )
    xp_growth_daily: List[Dict[str, Any]] = []
    cum_xp = max(0.0, xp_before_window)
    cur_d = dt_start.date()
    end_d = dt_end.date()
    # Cap daily points to 180 days max for clean charts
    if (end_d - cur_d).days > 180:
        cur_d = end_d - timedelta(days=180)
    while cur_d <= end_d:
        ds = cur_d.isoformat()
        delta = daily_xp_gain.get(ds, 0.0)
        cum_xp = max(0.0, cum_xp + delta)
        xp_growth_daily.append(
            {
                "date": ds,
                "label": cur_d.strftime("%b %d"),
                "xp_delta": round(delta, 1),
                "cumulative_xp": int(round(cum_xp)),
            }
        )
        cur_d += timedelta(days=1)

    # Heatmap (last 12 weeks / 84 days up to dt_end)
    hm_start = max(dt_start.date(), end_d - timedelta(days=83))
    activity_heatmap: List[Dict[str, Any]] = []
    hm_cur = hm_start
    while hm_cur <= end_d:
        ds = hm_cur.isoformat()
        cnt = heatmap_counts[ds]["submissions"]
        acc = heatmap_counts[ds]["accepted"]
        level = 0 if cnt == 0 else (1 if cnt <= 2 else (2 if cnt <= 5 else (3 if cnt <= 9 else 4)))
        activity_heatmap.append(
            {
                "date": ds,
                "submissions": cnt,
                "accepted": acc,
                "level": level,
            }
        )
        hm_cur += timedelta(days=1)

    # Topic performance + strengths & weaknesses
    topic_performance: List[Dict[str, Any]] = []
    for topic, ts in topic_stats.items():
        acc = round((ts["accepted"] / ts["submissions"]) * 100.0, 1) if ts["submissions"] else 0.0
        avg_sc = round(sum(ts["scores"]) / len(ts["scores"]), 2) if ts["scores"] else 0.0
        topic_performance.append(
            {
                "topic": topic,
                "problems_attempted": len(ts["attempted"]),
                "problems_solved": len(ts["solved"]),
                "submissions": ts["submissions"],
                "accepted": ts["accepted"],
                "accuracy": acc,
                "avg_score": avg_sc,
            }
        )
    topic_performance.sort(key=lambda x: (-x["problems_solved"], -x["accuracy"], x["topic"]))

    strengths = [t["topic"] for t in topic_performance if t["accuracy"] >= 70.0 and t["problems_solved"] >= 1][:4]
    weaknesses = [t["topic"] for t in sorted(topic_performance, key=lambda x: (x["accuracy"], x["problems_solved"])) if t["accuracy"] < 60.0][:4]

    # Accuracy & period-over-period improvement
    win_total = len(window_subs)
    win_acc = sum(1 for s in window_subs if s.status == STATUS_ACCEPTED)
    win_accuracy = round((win_acc / win_total) * 100.0, 1) if win_total else 0.0

    prev_total = len(prev_subs)
    prev_acc = sum(1 for s in prev_subs if s.status == STATUS_ACCEPTED)
    prev_accuracy = round((prev_acc / prev_total) * 100.0, 1) if prev_total else 0.0

    win_solved = len({s.problem_id for s in window_subs if s.status == STATUS_ACCEPTED})
    prev_solved = len({s.problem_id for s in prev_subs if s.status == STATUS_ACCEPTED})

    all_active_dates = [_as_naive_utc(s.submitted_at).date() for s in all_subs if s.submitted_at]
    current_streak, longest_streak = _compute_streaks(all_active_dates, today)

    total_attempted = len({s.problem_id for s in all_subs})
    total_accepted_all = sum(1 for s in all_subs if s.status == STATUS_ACCEPTED)
    overall_accuracy = round((total_accepted_all / len(all_subs)) * 100.0, 1) if all_subs else 0.0
    avg_marks_pct = round(sum(marks_pcts) / len(marks_pcts), 1) if marks_pcts else 0.0

    active_penalties = [p for p in penalties if not p.excused and p.status in ("late", "missed")]
    serialized_penalties = [
        serialize_student_penalty(
            p,
            activity_title=pen_titles.get((p.activity_type, p.activity_id)),
            student_name=student.name,
            student_email=student.email,
        )
        for p in penalties
    ]

    # Exact assigned/submitted/pending/overdue counts & overall submission % (only assigned activities)
    include_t = not activity_type or activity_type == "coding_test"
    include_a = not activity_type or activity_type == "assignment"
    include_p = not activity_type or activity_type == "practical"

    assigned_t_cnt = len(all_tests) if include_t else 0
    assigned_a_cnt = len(my_asgn_rows) if include_a else 0
    assigned_p_cnt = len(my_prac_rows) if include_p else 0
    comp_t_cnt = completed_tests if include_t else 0
    comp_a_cnt = completed_assignments if include_a else 0
    comp_p_cnt = completed_practicals if include_p else 0

    total_assigned_all = assigned_t_cnt + assigned_a_cnt + assigned_p_cnt
    total_submitted_all = comp_t_cnt + comp_a_cnt + comp_p_cnt
    pending_all = max(0, total_assigned_all - total_submitted_all)
    overall_sub_pct = round((total_submitted_all / total_assigned_all) * 100.0, 1) if total_assigned_all > 0 else 0.0

    # Unified submission history & XP history (reusing existing assignment/practical/test/penalty data)
    submission_history: List[Dict[str, Any]] = []
    xp_history: List[Dict[str, Any]] = []
    overdue_all = 0

    if include_a:
        for ast, asgn in my_asgn_rows:
            aps = asgn_probs_map.get(asgn.id, [])
            req_pids = {ap.problem_id for ap in aps}
            max_m = round(sum(float(ap.marks or 10.0) for ap in aps), 2) or 10.0
            a_subs = subs_by_asgn.get(asgn.id, [])
            sub_pids = {s.problem_id for s in a_subs if not req_pids or s.problem_id in req_pids}
            is_comp = (len(req_pids) > 0 and len(sub_pids) >= len(req_pids)) or (len(req_pids) == 0 and len(a_subs) > 0)
            latest_at = max((_as_naive_utc(s.submitted_at) for s in a_subs if s.submitted_at), default=None)
            is_late = bool(asgn.deadline and latest_at and latest_at > _as_naive_utc(asgn.deadline))
            is_over = bool(not is_comp and asgn.deadline and now > _as_naive_utc(asgn.deadline))
            if is_over:
                overdue_all += 1
            best_p: Dict[int, float] = {}
            best_ratio: Dict[int, float] = {}
            for s in a_subs:
                if s.status in TERMINAL_STATUSES:
                    best_p[s.problem_id] = max(best_p.get(s.problem_id, 0.0), float(s.score or 0.0))
                    r = (min(1.0, float(s.passed_count) / float(s.total_count)) if (s.total_count and s.passed_count) else (1.0 if s.status == STATUS_ACCEPTED else 0.0))
                    best_ratio[s.problem_id] = max(best_ratio.get(s.problem_id, 0.0), r)
            sp = pen_map.get(("assignment", asgn.id))
            orig_m = round(sum(best_p.values()), 2) if is_comp else None
            final_m = round(float(sp.final_marks), 2) if (is_comp and sp and not sp.excused and sp.final_marks is not None) else orig_m
            xp_e = int(round(sum(XP_PER_PROBLEM * r for r in best_ratio.values())))
            st_lbl = "Overdue" if is_over else ("Late" if is_late else ("Evaluated" if (is_comp and all(s.status in TERMINAL_STATUSES for s in a_subs)) else ("Submitted" if is_comp else ("In Progress" if a_subs else "Pending"))))
            submission_history.append({
                "activity_id": asgn.id,
                "activity_name": asgn.title,
                "activity_type": "Assignment",
                "assigned_date": ast.assigned_at or asgn.created_at,
                "deadline": asgn.deadline,
                "submitted_at": latest_at,
                "status": st_lbl,
                "marks_obtained": final_m,
                "max_marks": max_m,
                "xp_earned": xp_e,
                "is_overdue": is_over,
                "is_late": is_late,
            })
            if xp_e > 0:
                xp_history.append({
                    "date": latest_at or ast.assigned_at or asgn.created_at,
                    "activity_name": asgn.title,
                    "activity_type": "Assignment",
                    "xp_change": xp_e,
                    "category": "earned",
                    "status": st_lbl,
                })

    if include_p:
        for ps, prac in my_prac_rows:
            max_m = round(float(prac.max_marks or 10.0), 2)
            st = ps.status or "Not Started"
            is_comp = st in COMPLETED_PRACTICAL_STATUSES
            is_late = st == "Late Submission" or bool(prac.deadline and ps.submitted_at and _as_naive_utc(ps.submitted_at) > _as_naive_utc(prac.deadline))
            is_over = bool(not is_comp and prac.deadline and now > _as_naive_utc(prac.deadline))
            if is_over:
                overdue_all += 1
            sp = pen_map.get(("practical", prac.id))
            orig_m = round(float(ps.marks_obtained), 2) if ps.marks_obtained is not None else None
            final_m = round(float(sp.final_marks), 2) if (orig_m is not None and sp and not sp.excused and sp.final_marks is not None) else orig_m
            xp_e = int(round((final_m / max_m) * XP_PER_PROBLEM)) if (final_m is not None and max_m > 0) else 0
            st_lbl = "Overdue" if is_over else st
            submission_history.append({
                "activity_id": prac.id,
                "activity_name": f"Practical #{prac.practical_number}: {prac.title}",
                "activity_type": "Practical",
                "assigned_date": ps.assigned_at or prac.created_at,
                "deadline": prac.deadline,
                "submitted_at": ps.submitted_at,
                "status": st_lbl,
                "marks_obtained": final_m,
                "max_marks": max_m,
                "xp_earned": xp_e,
                "is_overdue": is_over,
                "is_late": is_late,
            })
            if xp_e > 0:
                xp_history.append({
                    "date": ps.evaluated_at or ps.submitted_at or ps.assigned_at,
                    "activity_name": f"Practical #{prac.practical_number}: {prac.title}",
                    "activity_type": "Practical",
                    "xp_change": xp_e,
                    "category": "earned",
                    "status": st_lbl,
                })

    if include_t:
        for t in all_tests:
            cts = cts_by_tid.get(t.id)
            max_m = round(sum(float(ctp.marks or 10.0) for ctp in test_probs_map.get(t.id, [])), 2) or 10.0
            is_comp = bool(cts and cts.status in COMPLETED_TEST_STATUSES)
            is_over = bool(not is_comp and t.end_time and now > _as_naive_utc(t.end_time))
            if is_over:
                overdue_all += 1
            sp = pen_map.get(("coding_test", t.id))
            orig_m = round(float(cts.score or 0.0), 2) if (cts and is_comp) else None
            final_m = round(float(sp.final_marks), 2) if (is_comp and sp and not sp.excused and sp.final_marks is not None) else orig_m
            xp_e = int(cts.xp_awarded_amount or 0) if (cts and cts.xp_awarded) else (int(round(final_m)) if (is_comp and final_m) else 0)
            st_lbl = "Overdue" if is_over else ("Completed" if is_comp else (cts.status if cts else "Pending"))
            submission_history.append({
                "activity_id": t.id,
                "activity_name": t.title,
                "activity_type": "Coding Test",
                "assigned_date": (cts.assigned_at if cts and cts.assigned_at else t.created_at),
                "deadline": t.end_time,
                "submitted_at": cts.submitted_at if cts else None,
                "status": st_lbl,
                "marks_obtained": final_m,
                "max_marks": max_m,
                "xp_earned": xp_e,
                "is_overdue": is_over,
                "is_late": bool(sp and sp.status == "late"),
            })
            if xp_e > 0:
                xp_history.append({
                    "date": (cts.xp_awarded_at or cts.submitted_at) if cts else t.created_at,
                    "activity_name": t.title,
                    "activity_type": "Coding Test",
                    "xp_change": xp_e,
                    "category": "earned",
                    "status": st_lbl,
                })

    for p in penalties:
        if not p.excused and p.xp_deduction and p.xp_deduction > 0:
            xp_history.append({
                "date": p.effective_at or p.first_applied_at,
                "activity_name": pen_titles.get((p.activity_type, p.activity_id), f"{p.activity_type} #{p.activity_id}"),
                "activity_type": p.activity_type.replace("_", " ").title(),
                "xp_change": -int(p.xp_deduction),
                "category": "penalty",
                "status": p.status.title(),
            })

    submission_history.sort(
        key=lambda r: _as_naive_utc(r["submitted_at"] or r["assigned_date"]) or datetime.min,
        reverse=True,
    )
    xp_history.sort(
        key=lambda r: _as_naive_utc(r["date"]) or datetime.min,
        reverse=True,
    )

    is_act = student.is_active is not False
    acc_status = "deactivated" if not is_act else ("active" if student.password_hash else "invited")

    result: Dict[str, Any] = {
        "course": (
            {
                "id": course_obj.id,
                "name": course_obj.name,
                "academic_year": course_obj.academic_year,
                "department": course_obj.department,
                "division": course_obj.division,
                "semester": course_obj.semester,
                "batch": course_obj.batch,
                "academic_session": course_obj.academic_session,
            }
            if course_obj
            else None
        ),
        "course_rank": course_rank,
        "course_total_students": course_total_students,
        "student": {
            "id": student.id,
            "student_code": f"STU-{student.id:04d}",
            "name": student.name,
            "email": student.email,
            "roll_number": roll_info.get("roll_number"),
            "course_id": roll_info.get("course_id"),
            "course_name": roll_info.get("course_name"),
            "department": roll_info.get("department"),
            "academic_year": roll_info.get("academic_year"),
            "division": roll_info.get("division"),
            "account_status": acc_status,
            "is_active": is_act,
            "enrollments": roll_info.get("enrollments", []),
            "joined_at": student.created_at,
        },
        "period": norm_period,
        "start_date": dt_start.date().isoformat(),
        "end_date": dt_end.date().isoformat(),
        "summary": {
            "total_problems_attempted": total_attempted,
            "total_problems_solved": xp_info["problems_solved"],
            "total_submissions": len(all_subs),
            "accepted_submissions": total_accepted_all,
            "window_submissions": win_total,
            "window_accepted": win_acc,
            "coding_accuracy": overall_accuracy,
            "window_accuracy": win_accuracy,
            "total_assigned_activities": total_assigned_all,
            "total_submitted_activities": total_submitted_all,
            "pending_activities": pending_all,
            "overdue_activities": overdue_all,
            "overall_submission_pct": overall_sub_pct,
            "completed_assignments": completed_assignments,
            "total_assignments": len(my_asgn_rows),
            "assignment_completion_pct": round((completed_assignments / len(my_asgn_rows)) * 100.0, 1) if my_asgn_rows else 0.0,
            "completed_practicals": completed_practicals,
            "total_practicals": len(my_prac_rows),
            "practical_completion_pct": round((completed_practicals / len(my_prac_rows)) * 100.0, 1) if my_prac_rows else 0.0,
            "completed_coding_tests": completed_tests,
            "total_coding_tests": len(all_tests),
            "average_marks": avg_marks_pct,
            "gross_xp": xp_info["gross_xp"],
            "xp_deducted": xp_info["xp_deducted"],
            "total_xp": xp_info["xp"],
            "current_streak": current_streak,
            "longest_streak": longest_streak,
            "late_submissions": late_submissions_count,
            "missed_deadlines": missed_deadlines_count,
            "active_penalties_count": len(active_penalties),
            "total_penalty_marks": round(sum(float(p.penalty_marks or 0.0) for p in active_penalties), 2),
            "improvement": {
                "submissions_delta": win_total - prev_total,
                "solved_delta": win_solved - prev_solved,
                "accuracy_delta": round(win_accuracy - prev_accuracy, 1),
                "previous_accuracy": prev_accuracy,
                "previous_solved": prev_solved,
            },
        },
        "weekly_progress": weekly_progress,
        "monthly_progress": monthly_progress,
        "xp_growth": xp_growth_daily,
        "activity_heatmap": activity_heatmap,
        "submission_breakdown": [
            {"status": st, "count": cnt}
            for st, cnt in sorted(status_breakdown.items(), key=lambda x: -x[1])
        ],
        "topic_performance": topic_performance,
        "strengths": strengths,
        "weaknesses": weaknesses,
        "penalties": serialized_penalties,
        "xp_history": xp_history,
        "submission_history": submission_history,
    }

    if include_activity_records:
        result["assignment_records"] = assignment_records
        result["practical_records"] = practical_records
        result["coding_test_records"] = coding_test_records
        result["recent_submissions"] = [
            {
                "id": s.id,
                "problem_id": s.problem_id,
                "problem_title": probs_map[s.problem_id].title if s.problem_id in probs_map else f"Problem #{s.problem_id}",
                "language": s.language,
                "status": s.status,
                "score": round(float(s.score or 0.0), 2),
                "submission_type": s.submission_type,
                "submitted_at": s.submitted_at,
            }
            for s in reversed(all_subs[-15:])
        ]

    return result


def build_class_analytics(
    db: Session,
    *,
    period: str = "monthly",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    student_id: Optional[int] = None,
    assignment_id: Optional[int] = None,
    practical_id: Optional[int] = None,
    coding_test_id: Optional[int] = None,
    course_id: Optional[int] = None,
    academic_year: Optional[str] = None,
    division: Optional[str] = None,
    roll_number: Optional[str] = None,
    activity_type: Optional[str] = None,
    allowed_student_ids: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """
    Overall Class (or Course-Scoped) Performance Analytics for teachers/admins.
    When `course_id` is supplied, every metric, student, activity, XP value, and leaderboard
    entry is strictly scoped to that course.
    """
    sync_all_overdue_penalties(db)
    db.commit()

    dt_start, dt_end, norm_period = parse_date_window(period, start_date, end_date)
    now = datetime.utcnow()

    course_obj: Optional[Course] = None
    course_acts: Optional[Dict[str, set]] = None
    if course_id is not None:
        course_obj = db.query(Course).filter(Course.id == course_id).first()
        course_acts = get_course_activity_ids(db, course_id)
        course_sids = get_course_student_ids(db, course_id, active_only=True)
        if allowed_student_ids is None:
            allowed_student_ids = course_sids
        else:
            allowed_set = set(allowed_student_ids)
            allowed_student_ids = [sid for sid in course_sids if sid in allowed_set]

    # Optional course metadata filters (academic_year / division) when no explicit course_id is chosen
    if course_id is None and (academic_year or division):
        cq = db.query(Course.id).filter(Course.status == "active")
        if academic_year and academic_year.strip():
            cq = cq.filter(Course.academic_year.ilike(f"%{academic_year.strip()}%"))
        if division and division.strip():
            cq = cq.filter(Course.division.ilike(f"%{division.strip()}%"))
        matched_cids = [cid for (cid,) in cq.all()]
        meta_sids = (
            [
                uid
                for (uid,) in db.query(CourseMembership.user_id)
                .filter(
                    CourseMembership.course_id.in_(matched_cids),
                    CourseMembership.role == "student",
                    CourseMembership.enrollment_status == "active",
                )
                .distinct()
                .all()
            ]
            if matched_cids
            else []
        )
        if allowed_student_ids is None:
            allowed_student_ids = meta_sids
        else:
            ms_set = set(meta_sids)
            allowed_student_ids = [sid for sid in allowed_student_ids if sid in ms_set]

    stu_q = db.query(User).filter(User.role == "student", User.is_active.is_(True))
    if allowed_student_ids is not None:
        if not allowed_student_ids:
            stu_q = stu_q.filter(User.id == -1)
        else:
            stu_q = stu_q.filter(User.id.in_(allowed_student_ids))
    if student_id is not None:
        stu_q = stu_q.filter(User.id == student_id)
    students = stu_q.order_by(User.name.asc()).all()
    roll_map = get_student_roll_map(db, [s.id for s in students], course_id=course_id)
    if roll_number and roll_number.strip():
        rn_q = roll_number.strip().lower()
        students = [
            s for s in students
            if (roll_map.get(s.id, {}).get("roll_number") or "").lower().find(rn_q) >= 0
        ]
    student_ids = [s.id for s in students]

    # Batch load submissions (filtered by course & optional activity filters)
    sub_q = db.query(Submission).filter(Submission.user_id.in_(student_ids)) if student_ids else None
    all_subs: List[Submission] = sub_q.all() if sub_q is not None else []
    if course_acts is not None:
        all_subs = [
            s for s in all_subs
            if (
                (s.submission_type == "assignment" and s.assignment_id in course_acts["assignment"])
                or (s.submission_type == "practical" and s.practical_id in course_acts["practical"])
                or (s.submission_type == "coding_test" and s.coding_test_id in course_acts["coding_test"])
                or (s.submission_type == "practice" and s.problem_id in course_acts["problem"])
            )
        ]

    filtered_subs = all_subs
    if assignment_id is not None:
        filtered_subs = [s for s in filtered_subs if s.assignment_id == assignment_id]
    if practical_id is not None:
        filtered_subs = [s for s in filtered_subs if s.practical_id == practical_id]
    if coding_test_id is not None:
        filtered_subs = [s for s in filtered_subs if s.coding_test_id == coding_test_id]

    window_subs = [
        s for s in filtered_subs
        if s.submitted_at and dt_start <= _as_naive_utc(s.submitted_at) <= dt_end
    ]

    # Activities (optionally narrowed by activity_type)
    inc_asgn = not activity_type or activity_type == "assignment"
    inc_prac = not activity_type or activity_type == "practical"
    inc_test = not activity_type or activity_type == "coding_test"

    asgn_q = db.query(Assignment).filter(Assignment.archived_at.is_(None))
    if course_acts is not None:
        asgn_q = asgn_q.filter(Assignment.id.in_(course_acts["assignment"])) if course_acts["assignment"] else asgn_q.filter(Assignment.id == -1)
    if assignment_id is not None:
        asgn_q = asgn_q.filter(Assignment.id == assignment_id)
    assignments = asgn_q.all() if inc_asgn else []
    asgn_ids = [a.id for a in assignments]

    prac_q = db.query(AcademicPractical).filter(AcademicPractical.archived_at.is_(None))
    if course_acts is not None:
        prac_q = prac_q.filter(AcademicPractical.id.in_(course_acts["practical"])) if course_acts["practical"] else prac_q.filter(AcademicPractical.id == -1)
    if practical_id is not None:
        prac_q = prac_q.filter(AcademicPractical.id == practical_id)
    practicals = prac_q.all() if inc_prac else []
    prac_ids = [p.id for p in practicals]

    test_q = db.query(CodingTest).filter(CodingTest.archived_at.is_(None))
    if course_acts is not None:
        test_q = test_q.filter(CodingTest.id.in_(course_acts["coding_test"])) if course_acts["coding_test"] else test_q.filter(CodingTest.id == -1)
    if coding_test_id is not None:
        test_q = test_q.filter(CodingTest.id == coding_test_id)
    coding_tests = test_q.all() if inc_test else []
    test_ids = [t.id for t in coding_tests]

    # Batch load relations
    asgn_probs: Dict[int, List[AssignmentProblem]] = defaultdict(list)
    if asgn_ids:
        for ap in db.query(AssignmentProblem).filter(AssignmentProblem.assignment_id.in_(asgn_ids)).all():
            asgn_probs[ap.assignment_id].append(ap)

    asgn_students: Dict[int, List[AssignmentStudent]] = defaultdict(list)
    if asgn_ids and student_ids:
        for ast in (
            db.query(AssignmentStudent)
            .filter(AssignmentStudent.assignment_id.in_(asgn_ids), AssignmentStudent.student_id.in_(student_ids))
            .all()
        ):
            asgn_students[ast.assignment_id].append(ast)

    prac_students: Dict[int, List[AcademicPracticalStudent]] = defaultdict(list)
    if prac_ids and student_ids:
        for ps in (
            db.query(AcademicPracticalStudent)
            .filter(AcademicPracticalStudent.practical_id.in_(prac_ids), AcademicPracticalStudent.student_id.in_(student_ids))
            .all()
        ):
            prac_students[ps.practical_id].append(ps)

    test_probs: Dict[int, List[CodingTestProblem]] = defaultdict(list)
    if test_ids:
        for ctp in db.query(CodingTestProblem).filter(CodingTestProblem.coding_test_id.in_(test_ids)).all():
            test_probs[ctp.coding_test_id].append(ctp)

    all_cts: List[CodingTestStudent] = (
        db.query(CodingTestStudent)
        .filter(CodingTestStudent.student_id.in_(student_ids))
        .all()
        if student_ids
        else []
    )
    cts_by_key: Dict[Tuple[int, int], CodingTestStudent] = {
        (c.coding_test_id, c.student_id): c for c in all_cts
    }

    all_penalties: List[StudentPenalty] = (
        db.query(StudentPenalty)
        .filter(StudentPenalty.student_id.in_(student_ids), StudentPenalty.status != "cleared")
        .all()
        if student_ids
        else []
    )
    if course_acts is not None:
        all_penalties = [
            p for p in all_penalties
            if (
                (p.activity_type == "assignment" and p.activity_id in course_acts["assignment"])
                or (p.activity_type == "practical" and p.activity_id in course_acts["practical"])
                or (p.activity_type == "coding_test" and p.activity_id in course_acts["coding_test"])
            )
        ]
    penalties_by_stu: Dict[int, List[StudentPenalty]] = defaultdict(list)
    pen_by_key: Dict[Tuple[str, int, int], StudentPenalty] = {}
    for p in all_penalties:
        penalties_by_stu[p.student_id].append(p)
        pen_by_key[(p.activity_type, p.activity_id, p.student_id)] = p

    course_leaderboard: Optional[List[Dict[str, Any]]] = None
    if course_id is not None:
        course_leaderboard = compute_course_xp_and_leaderboard(db, course_id, period="overall", show_email=True)
        xp_map = {
            r["user_id"]: {
                "gross_xp": r["gross_xp"],
                "xp_deducted": r["xp_deducted"],
                "xp": r["xp"],
                "problems_solved": r["problems_solved"],
                "tests_completed": r["tests_completed"],
            }
            for r in course_leaderboard
        }
    else:
        xp_map = _compute_batch_xp(db, student_ids, all_subs=all_subs, all_cts=all_cts)

    # Index submissions by student and by (assignment_id, student_id)
    subs_by_stu: Dict[int, List[Submission]] = defaultdict(list)
    asgn_subs_by_key: Dict[Tuple[int, int], List[Submission]] = defaultdict(list)
    for s in all_subs:
        subs_by_stu[s.user_id].append(s)
        if s.submission_type == "assignment" and s.assignment_id:
            asgn_subs_by_key[(s.assignment_id, s.user_id)].append(s)

    # Per-student aggregates
    stu_asgn_assigned: Dict[int, int] = defaultdict(int)
    stu_asgn_done: Dict[int, int] = defaultdict(int)
    stu_prac_assigned: Dict[int, int] = defaultdict(int)
    stu_prac_done: Dict[int, int] = defaultdict(int)
    stu_test_assigned: Dict[int, int] = defaultdict(int)
    stu_test_done: Dict[int, int] = defaultdict(int)
    stu_marks_pcts: Dict[int, List[float]] = defaultdict(list)
    stu_late_cnt: Dict[int, int] = defaultdict(int)
    stu_missed_cnt: Dict[int, int] = defaultdict(int)
    stu_pending_cnt: Dict[int, int] = defaultdict(int)
    stu_overdue_cnt: Dict[int, int] = defaultdict(int)

    pending_overdue_activities: List[Dict[str, Any]] = []
    total_asgn_pairs = 0
    total_asgn_done = 0

    for a in assignments:
        req_pids = {ap.problem_id for ap in asgn_probs.get(a.id, [])}
        max_m = round(sum(float(ap.marks or 10.0) for ap in asgn_probs.get(a.id, [])), 2) or 10.0
        a_done_cnt = 0
        a_late_cnt = 0
        a_pending_cnt = 0
        for ast in asgn_students.get(a.id, []):
            sid = ast.student_id
            stu_asgn_assigned[sid] += 1
            total_asgn_pairs += 1
            s_list = asgn_subs_by_key.get((a.id, sid), [])
            sub_pids = {s.problem_id for s in s_list if not req_pids or s.problem_id in req_pids}
            done = (len(req_pids) > 0 and len(sub_pids) >= len(req_pids)) or (len(req_pids) == 0 and len(s_list) > 0)
            latest_at = max((_as_naive_utc(s.submitted_at) for s in s_list if s.submitted_at), default=None)
            is_late = bool(a.deadline and latest_at and latest_at > _as_naive_utc(a.deadline))
            is_missed = bool(a.deadline and not s_list and now > _as_naive_utc(a.deadline))
            if done:
                stu_asgn_done[sid] += 1
                total_asgn_done += 1
                a_done_cnt += 1
            else:
                stu_pending_cnt[sid] += 1
                a_pending_cnt += 1
                if a.deadline and now > _as_naive_utc(a.deadline):
                    stu_overdue_cnt[sid] += 1
            if is_late:
                stu_late_cnt[sid] += 1
                a_late_cnt += 1
            if is_missed:
                stu_missed_cnt[sid] += 1

            best_p: Dict[int, float] = {}
            for s in s_list:
                if s.status in TERMINAL_STATUSES:
                    best_p[s.problem_id] = max(best_p.get(s.problem_id, 0.0), float(s.score or 0.0))
            orig_m = sum(best_p.values())
            sp = pen_by_key.get(("assignment", a.id, sid))
            final_m = float(sp.final_marks) if (sp and not sp.excused and sp.final_marks is not None) else orig_m
            if done or is_missed:
                stu_marks_pcts[sid].append(round((final_m / max_m) * 100.0, 2) if max_m > 0 else 0.0)

        if a_pending_cnt > 0:
            is_overdue = bool(a.deadline and now > _as_naive_utc(a.deadline))
            pending_overdue_activities.append(
                {
                    "activity_type": "assignment",
                    "activity_id": a.id,
                    "title": a.title,
                    "deadline": a.deadline,
                    "is_overdue": is_overdue,
                    "total_assigned": len(asgn_students.get(a.id, [])),
                    "completed_count": a_done_cnt,
                    "pending_count": a_pending_cnt,
                    "late_count": a_late_cnt,
                }
            )

    total_prac_pairs = 0
    total_prac_done = 0
    for prac in practicals:
        max_m = round(float(prac.max_marks or 10.0), 2)
        p_done = 0
        p_pending = 0
        p_late = 0
        for ps in prac_students.get(prac.id, []):
            sid = ps.student_id
            stu_prac_assigned[sid] += 1
            total_prac_pairs += 1
            st = ps.status or "Not Started"
            done = st in COMPLETED_PRACTICAL_STATUSES
            is_late = st == "Late Submission" or bool(prac.deadline and ps.submitted_at and _as_naive_utc(ps.submitted_at) > _as_naive_utc(prac.deadline))
            is_missed = bool(prac.deadline and ps.submitted_at is None and now > _as_naive_utc(prac.deadline))
            if done:
                stu_prac_done[sid] += 1
                total_prac_done += 1
                p_done += 1
            else:
                stu_pending_cnt[sid] += 1
                p_pending += 1
                if prac.deadline and now > _as_naive_utc(prac.deadline):
                    stu_overdue_cnt[sid] += 1
            if is_late:
                stu_late_cnt[sid] += 1
                p_late += 1
            if is_missed:
                stu_missed_cnt[sid] += 1
            orig_m = float(ps.marks_obtained or 0.0) if ps.marks_obtained is not None else 0.0
            sp = pen_by_key.get(("practical", prac.id, sid))
            final_m = float(sp.final_marks) if (sp and not sp.excused and sp.final_marks is not None) else orig_m
            if ps.marks_obtained is not None or is_missed:
                stu_marks_pcts[sid].append(round((final_m / max_m) * 100.0, 2) if max_m > 0 else 0.0)

        if p_pending > 0:
            is_overdue = bool(prac.deadline and now > _as_naive_utc(prac.deadline))
            pending_overdue_activities.append(
                {
                    "activity_type": "practical",
                    "activity_id": prac.id,
                    "title": f"Practical #{prac.practical_number}: {prac.title}",
                    "deadline": prac.deadline,
                    "is_overdue": is_overdue,
                    "total_assigned": len(prac_students.get(prac.id, [])),
                    "completed_count": p_done,
                    "pending_count": p_pending,
                    "late_count": p_late,
                }
            )

    total_test_pairs = 0
    total_test_done = 0
    test_score_pcts: List[float] = []
    for t in coding_tests:
        max_m = round(sum(float(ctp.marks or 10.0) for ctp in test_probs.get(t.id, [])), 2) or 10.0
        is_restricted = bool(getattr(t, "is_restricted_assignment", False))
        t_assigned_cnt = 0
        t_done = 0
        t_pending = 0
        for sid in student_ids:
            cts = cts_by_key.get((t.id, sid))
            if is_restricted and cts is None:
                continue  # Never count unassigned restricted coding tests in denominator!
            t_assigned_cnt += 1
            total_test_pairs += 1
            stu_test_assigned[sid] += 1
            done = bool(cts and cts.status in COMPLETED_TEST_STATUSES)
            is_missed = bool(t.end_time and not done and now > _as_naive_utc(t.end_time))
            if done:
                stu_test_done[sid] += 1
                total_test_done += 1
                t_done += 1
            else:
                stu_pending_cnt[sid] += 1
                t_pending += 1
                if t.end_time and now > _as_naive_utc(t.end_time):
                    stu_overdue_cnt[sid] += 1
            if is_missed:
                stu_missed_cnt[sid] += 1
            orig_m = float(cts.score or 0.0) if cts and cts.score is not None else 0.0
            sp = pen_by_key.get(("coding_test", t.id, sid))
            final_m = float(sp.final_marks) if (sp and not sp.excused and sp.final_marks is not None) else orig_m
            if done or is_missed:
                pct = round((final_m / max_m) * 100.0, 2) if max_m > 0 else 0.0
                stu_marks_pcts[sid].append(pct)
                if done:
                    test_score_pcts.append(pct)
        if t_pending > 0:
            is_overdue = bool(t.end_time and now > _as_naive_utc(t.end_time))
            pending_overdue_activities.append(
                {
                    "activity_type": "coding_test",
                    "activity_id": t.id,
                    "title": t.title,
                    "deadline": t.end_time,
                    "is_overdue": is_overdue,
                    "total_assigned": t_assigned_cnt,
                    "completed_count": t_done,
                    "pending_count": t_pending,
                    "late_count": 0,
                }
            )

    pending_overdue_activities.sort(key=lambda x: (not x["is_overdue"], x["deadline"] or now))

    # Student-wise comparison & students needing attention
    student_comparison: List[Dict[str, Any]] = []
    students_needing_attention: List[Dict[str, Any]] = []
    all_stu_avg_marks: List[float] = []
    active_students_cnt = 0
    two_weeks_ago = now - timedelta(days=14)

    for stu in students:
        sid = stu.id
        s_subs = subs_by_stu.get(sid, [])
        s_acc = sum(1 for s in s_subs if s.status == STATUS_ACCEPTED)
        accuracy = round((s_acc / len(s_subs)) * 100.0, 1) if s_subs else 0.0
        last_active = max((_as_naive_utc(s.submitted_at) for s in s_subs if s.submitted_at), default=None)
        if last_active and last_active >= two_weeks_ago:
            active_students_cnt += 1

        avg_m = round(sum(stu_marks_pcts[sid]) / len(stu_marks_pcts[sid]), 1) if stu_marks_pcts[sid] else 0.0
        if stu_marks_pcts[sid]:
            all_stu_avg_marks.append(avg_m)

        a_asg = stu_asgn_assigned[sid]
        a_done = stu_asgn_done[sid]
        p_asg = stu_prac_assigned[sid]
        p_done = stu_prac_done[sid]
        t_asg = stu_test_assigned[sid]
        t_done = stu_test_done[sid]
        tot_asg = a_asg + p_asg + t_asg
        tot_done = a_done + p_done + t_done
        overall_sub_pct = round((tot_done / tot_asg) * 100.0, 1) if tot_asg > 0 else 0.0

        a_pct = round((a_done / a_asg) * 100.0, 1) if a_asg else 0.0
        p_pct = round((p_done / p_asg) * 100.0, 1) if p_asg else 0.0
        t_pct = round((t_done / t_asg) * 100.0, 1) if t_asg else 0.0
        xp_i = xp_map.get(sid, {"xp": 0, "xp_deducted": 0, "problems_solved": 0, "tests_completed": 0})
        active_pens = [p for p in penalties_by_stu.get(sid, []) if not p.excused and p.status in ("late", "missed")]
        rm = roll_map.get(sid, {})
        is_act = stu.is_active is not False

        row = {
            "student_id": sid,
            "student_code": f"STU-{sid:04d}",
            "name": stu.name,
            "email": stu.email,
            "roll_number": rm.get("roll_number"),
            "course_name": rm.get("course_name"),
            "academic_year": rm.get("academic_year"),
            "department": rm.get("department"),
            "division": rm.get("division"),
            "account_status": "deactivated" if not is_act else ("active" if stu.password_hash else "invited"),
            "is_active": is_act,
            "xp": xp_i["xp"],
            "xp_deducted": xp_i["xp_deducted"],
            "problems_solved": xp_i["problems_solved"],
            "total_submissions": len(s_subs),
            "accuracy": accuracy,
            "average_marks": avg_m,
            "coding_tests_assigned": t_asg,
            "coding_tests_submitted": t_done,
            "assignments_assigned": a_asg,
            "assignments_submitted": a_done,
            "practicals_assigned": p_asg,
            "practicals_submitted": p_done,
            "total_assigned_activities": tot_asg,
            "total_submitted_activities": tot_done,
            "overall_submission_pct": overall_sub_pct,
            "assignment_completion_pct": a_pct,
            "practical_completion_pct": p_pct,
            "coding_test_completion_pct": t_pct,
            "late_submissions": stu_late_cnt[sid],
            "missed_deadlines": stu_missed_cnt[sid],
            "pending_activities": stu_pending_cnt[sid],
            "overdue_activities": stu_overdue_cnt[sid],
            "active_penalties": len(active_pens),
            "last_active": last_active,
            "last_activity_date": last_active,
        }
        student_comparison.append(row)

        reasons: List[str] = []
        if stu_missed_cnt[sid] > 0:
            reasons.append(f"{stu_missed_cnt[sid]} missed deadline(s)")
        if stu_late_cnt[sid] >= 2:
            reasons.append(f"{stu_late_cnt[sid]} late submissions")
        if len(s_subs) >= 3 and accuracy < 40.0:
            reasons.append(f"Low accuracy ({accuracy}%)")
        if stu_marks_pcts[sid] and avg_m < 50.0:
            reasons.append(f"Low avg marks ({avg_m}%)")
        if last_active is None or last_active < two_weeks_ago:
            reasons.append("Inactive for 14+ days")

        if reasons:
            students_needing_attention.append(
                {
                    **row,
                    "reasons": reasons,
                    "risk_level": "high" if (stu_missed_cnt[sid] >= 2 or len(reasons) >= 3) else "medium",
                }
            )

    student_comparison.sort(key=lambda r: (-r["xp"], -r["average_marks"], r["name"].lower()))
    students_needing_attention.sort(key=lambda r: (0 if r["risk_level"] == "high" else 1, -r["missed_deadlines"], r["average_marks"]))

    # XP Distribution buckets
    xp_buckets = [
        {"label": "0 XP", "min": 0, "max": 0, "count": 0},
        {"label": "1–25 XP", "min": 1, "max": 25, "count": 0},
        {"label": "26–50 XP", "min": 26, "max": 50, "count": 0},
        {"label": "51–100 XP", "min": 51, "max": 100, "count": 0},
        {"label": "101+ XP", "min": 101, "max": 10**9, "count": 0},
    ]
    for r in student_comparison:
        v = r["xp"]
        for b in xp_buckets:
            if b["min"] <= v <= b["max"]:
                b["count"] += 1
                break

    # Weekly & Monthly class progress
    weekly_buckets: Dict[str, Dict[str, Any]] = {}
    cw = _week_start(dt_start.date())
    ew = _week_start(dt_end.date())
    while cw <= ew:
        k = cw.isoformat()
        weekly_buckets[k] = {"week_start": k, "label": cw.strftime("%b %d"), "submissions": 0, "accepted": 0, "active_students": set()}
        cw += timedelta(days=7)

    monthly_buckets: Dict[str, Dict[str, Any]] = {}
    ym = date(dt_start.year, dt_start.month, 1)
    ym_end = date(dt_end.year, dt_end.month, 1)
    while ym <= ym_end:
        mk = _month_key(ym)
        monthly_buckets[mk] = {"month": mk, "label": ym.strftime("%b %Y"), "submissions": 0, "accepted": 0, "active_students": set()}
        ym = date(ym.year + 1, 1, 1) if ym.month == 12 else date(ym.year, ym.month + 1, 1)

    for s in window_subs:
        dt_s = _as_naive_utc(s.submitted_at)
        wk = _week_start(dt_s.date()).isoformat()
        if wk in weekly_buckets:
            weekly_buckets[wk]["submissions"] += 1
            weekly_buckets[wk]["active_students"].add(s.user_id)
            if s.status == STATUS_ACCEPTED:
                weekly_buckets[wk]["accepted"] += 1
        mk = _month_key(dt_s.date())
        if mk in monthly_buckets:
            monthly_buckets[mk]["submissions"] += 1
            monthly_buckets[mk]["active_students"].add(s.user_id)
            if s.status == STATUS_ACCEPTED:
                monthly_buckets[mk]["accepted"] += 1

    weekly_progress = [
        {
            "week_start": b["week_start"],
            "label": b["label"],
            "submissions": b["submissions"],
            "accepted": b["accepted"],
            "active_students": len(b["active_students"]),
            "accuracy": round((b["accepted"] / b["submissions"]) * 100.0, 1) if b["submissions"] else 0.0,
        }
        for b in weekly_buckets.values()
    ]
    monthly_progress = [
        {
            "month": b["month"],
            "label": b["label"],
            "submissions": b["submissions"],
            "accepted": b["accepted"],
            "active_students": len(b["active_students"]),
            "accuracy": round((b["accepted"] / b["submissions"]) * 100.0, 1) if b["submissions"] else 0.0,
        }
        for b in monthly_buckets.values()
    ]

    total_all_pairs = total_asgn_pairs + total_prac_pairs + total_test_pairs
    total_all_done = total_asgn_done + total_prac_done + total_test_done
    overall_class_sub_pct = round((total_all_done / total_all_pairs) * 100.0, 1) if total_all_pairs else 0.0
    total_xp_dist = sum(r["xp"] for r in student_comparison)

    all_active_courses = db.query(Course.academic_year, Course.division).filter(Course.status == "active").all()
    avail_years = sorted({y for (y, _d) in all_active_courses if y})
    avail_divs = sorted({d for (_y, d) in all_active_courses if d})

    return {
        "course": (
            {
                "id": course_obj.id,
                "name": course_obj.name,
                "academic_year": course_obj.academic_year,
                "department": course_obj.department,
                "division": course_obj.division,
                "semester": course_obj.semester,
                "batch": course_obj.batch,
                "academic_session": course_obj.academic_session,
            }
            if course_obj
            else None
        ),
        "course_leaderboard": course_leaderboard,
        "period": norm_period,
        "start_date": dt_start.date().isoformat(),
        "end_date": dt_end.date().isoformat(),
        "summary": {
            "total_students": len(students),
            "active_students": active_students_cnt,
            "total_coding_tests": len(coding_tests),
            "total_assignments": len(assignments),
            "total_practicals": len(practicals),
            "overall_submission_pct": overall_class_sub_pct,
            "total_course_xp": total_xp_dist,
            "total_xp_distributed": total_xp_dist,
            "total_penalties": len(all_penalties),
            "average_class_marks": round(sum(all_stu_avg_marks) / len(all_stu_avg_marks), 1) if all_stu_avg_marks else 0.0,
            "assignment_completion_rate": round((total_asgn_done / total_asgn_pairs) * 100.0, 1) if total_asgn_pairs else 0.0,
            "practical_completion_rate": round((total_prac_done / total_prac_pairs) * 100.0, 1) if total_prac_pairs else 0.0,
            "coding_test_completion_rate": round((total_test_done / total_test_pairs) * 100.0, 1) if total_test_pairs else 0.0,
            "coding_test_avg_score": round(sum(test_score_pcts) / len(test_score_pcts), 1) if test_score_pcts else 0.0,
            "total_submissions": len(window_subs),
            "total_late_submissions": sum(stu_late_cnt.values()),
            "total_missed_deadlines": sum(stu_missed_cnt.values()),
            "total_overdue_activities": sum(stu_overdue_cnt.values()),
            "total_pending_activities": len(pending_overdue_activities),
            "students_needing_attention_count": len(students_needing_attention),
        },
        "xp_distribution": [{"label": b["label"], "count": b["count"]} for b in xp_buckets],
        "weekly_progress": weekly_progress,
        "monthly_progress": monthly_progress,
        "student_comparison": student_comparison,
        "pending_overdue_activities": pending_overdue_activities,
        "students_needing_attention": students_needing_attention,
        "filters": {
            "academic_years": avail_years,
            "divisions": avail_divs,
            "students": [{"id": s.id, "name": s.name} for s in db.query(User).filter(User.role == "student", User.is_active.is_(True)).order_by(User.name.asc()).all()],
            "assignments": [{"id": a.id, "title": a.title} for a in db.query(Assignment).filter(Assignment.archived_at.is_(None)).order_by(desc(Assignment.created_at)).all()],
            "practicals": [{"id": p.id, "title": f"#{p.practical_number}: {p.title}"} for p in db.query(AcademicPractical).filter(AcademicPractical.archived_at.is_(None)).order_by(AcademicPractical.practical_number.asc()).all()],
            "coding_tests": [{"id": t.id, "title": t.title} for t in db.query(CodingTest).filter(CodingTest.archived_at.is_(None)).order_by(desc(CodingTest.created_at)).all()],
        },
    }
