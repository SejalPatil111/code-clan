"""Advanced Academic Reporting Data Engine (Parts 1, 2 & 5).

Builds complete, mathematically accurate, database-backed datasets for:
- Overall Class Performance Report (7+ structured worksheets: Class Overview, 25-column
  Student-Wise Performance, Coding Test Summary, Assignment Summary, Practical Summary,
  Penalty Summary, Leaderboard, and Missing Submissions Tracker)
- Individual Student Detailed Performance Report (Student Profile & Weighted Summary,
  18-column Coding Test Performance, 11-column Assignment Performance, 11-column Practical
  Performance, 8-column Penalty History, and Topic/Trend Analysis)

Reuses existing analytics_service, courses, and penalties calculations so XP, marks,
penalties, and course scoping remain 100% consistent across all views and export formats.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import os
from typing import Any, Dict, List, Optional, Set, Tuple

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
    StudentPenalty,
    Submission,
    User,
)
from app.services.analytics_service import (
    COMPLETED_PRACTICAL_STATUSES,
    COMPLETED_TEST_STATUSES,
    XP_PER_PROBLEM,
    build_class_analytics,
    build_student_analytics,
)
from app.services.courses import (
    compute_course_xp_and_leaderboard,
    get_course_activity_ids,
    get_course_student_ids,
)
from app.services.penalties import resolve_activity_titles, sync_all_overdue_penalties
from app.services.roll_numbers import get_student_roll_map, roll_number_sort_key

# Configurable Academic Progress Status thresholds (distinct from official university grades)
THRESHOLD_EXCELLENT = float(os.getenv("REPORT_THRESHOLD_EXCELLENT", "85.0"))
THRESHOLD_GOOD = float(os.getenv("REPORT_THRESHOLD_GOOD", "70.0"))
THRESHOLD_AVERAGE = float(os.getenv("REPORT_THRESHOLD_AVERAGE", "50.0"))
THRESHOLD_MIN_COMPLETION = float(os.getenv("REPORT_THRESHOLD_MIN_COMPLETION", "50.0"))
INSTITUTION_NAME = os.getenv("INSTITUTION_NAME", "CodeClan Academic Department").strip()


def _as_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def classify_academic_status(
    avg_perf_pct: Optional[float],
    completion_pct: float,
    total_assigned: int,
) -> str:
    """
    Categorize student academic progress (explicitly a progress status, not a university grade).
    """
    if total_assigned > 0 and completion_pct < THRESHOLD_MIN_COMPLETION:
        return "Incomplete Academic Activities"
    if avg_perf_pct is None:
        return "Incomplete Academic Activities" if total_assigned > 0 else "No Graded Activities"
    if avg_perf_pct >= THRESHOLD_EXCELLENT:
        return "Excellent"
    if avg_perf_pct >= THRESHOLD_GOOD:
        return "Good"
    if avg_perf_pct >= THRESHOLD_AVERAGE:
        return "Average"
    return "Needs Improvement"


def classify_performance_trend(chronological_pcts: List[float]) -> str:
    """Determine Improving / Declining / Stable / Insufficient Data from chronological graded percentages."""
    if len(chronological_pcts) < 3:
        return "Insufficient Data"
    mid = len(chronological_pcts) // 2
    first_avg = sum(chronological_pcts[:mid]) / max(1, mid)
    second_avg = sum(chronological_pcts[mid:]) / max(1, len(chronological_pcts) - mid)
    diff = second_avg - first_avg
    if diff >= 5.0:
        return "Improving"
    if diff <= -5.0:
        return "Declining"
    return "Stable"


def _derive_student_strengths_and_improvements(
    *,
    t_asg: int,
    t_sub: int,
    t_pct_avg: Optional[float],
    a_asg: int,
    a_sub: int,
    p_asg: int,
    p_sub: int,
    coding_accuracy: float,
    weighted_pct: Optional[float],
    last_active: Optional[datetime],
    now: datetime,
) -> Tuple[str, str]:
    """Derive evidence-backed Strengths and Areas for Improvement strictly from student records."""
    strengths: List[str] = []
    improvements: List[str] = []

    if t_sub > 0 and t_pct_avg is not None and t_pct_avg >= 75.0:
        strengths.append("Consistently high coding test marks")
    elif t_asg > 0 and (t_sub == 0 or (t_pct_avg is not None and t_pct_avg < 50.0)):
        improvements.append("Low marks in coding assessments" if t_sub > 0 else "Pending coding test attempts")

    if a_asg > 0 and a_sub == a_asg:
        strengths.append("Strong assignment completion")
    elif a_asg > 0 and a_sub < a_asg:
        improvements.append(f"Incomplete assignments ({a_asg - a_sub} pending)")

    if p_asg > 0 and p_sub == p_asg:
        strengths.append("Good practical performance")
    elif p_asg > 0 and p_sub < p_asg:
        improvements.append(f"Pending practical submissions ({p_asg - p_sub} pending)")

    if coding_accuracy >= 70.0:
        strengths.append(f"High coding accuracy ({coding_accuracy}%)")
    elif coding_accuracy > 0 and coding_accuracy < 45.0:
        improvements.append(f"Low coding accuracy ({coding_accuracy}%)")

    if last_active is not None and (now - _as_naive_utc(last_active)).days <= 7:
        strengths.append("Consistent academic activity")
    elif last_active is None or (now - _as_naive_utc(last_active)).days >= 14:
        improvements.append("Extended inactivity (14+ days)")

    if weighted_pct is not None and weighted_pct >= 85.0 and "Consistently high coding test marks" not in strengths:
        strengths.append("Strong overall weighted marks")

    return (
        "; ".join(strengths) if strengths else "Building initial activity record",
        "; ".join(improvements) if improvements else "On track across assigned activities",
    )


def _resolve_student_course_meta(db: Session, student_ids: List[int], course_obj: Optional[Course]) -> Dict[int, Dict[str, str]]:
    """Resolve Department / Academic Year / Division / Course Name per student from real Course records."""
    if course_obj is not None:
        base = {
            "department": course_obj.department or "N/A",
            "academic_year": course_obj.academic_year or "N/A",
            "division": course_obj.division or "N/A",
            "course_name": course_obj.name or "N/A",
            "academic_session": course_obj.academic_session or "N/A",
        }
        return {sid: dict(base) for sid in student_ids}

    if not student_ids:
        return {}
    rows = (
        db.query(CourseMembership.user_id, Course)
        .join(Course, Course.id == CourseMembership.course_id)
        .filter(
            CourseMembership.user_id.in_(student_ids),
            CourseMembership.role == "student",
            CourseMembership.enrollment_status == "active",
            Course.status == "active",
        )
        .order_by(Course.is_legacy.asc(), Course.id.asc())
        .all()
    )
    meta: Dict[int, Dict[str, str]] = {}
    for uid, c in rows:
        if uid not in meta:
            meta[uid] = {
                "department": c.department or "N/A",
                "academic_year": c.academic_year or "N/A",
                "division": c.division or "N/A",
                "course_name": c.name or "N/A",
                "academic_session": c.academic_session or "N/A",
            }
    for sid in student_ids:
        meta.setdefault(
            sid,
            {
                "department": "N/A",
                "academic_year": "N/A",
                "division": "N/A",
                "course_name": "Department-Wide",
                "academic_session": "N/A",
            },
        )
    return meta


def _filter_course_ids_by_meta(
    db: Session,
    *,
    academic_year: Optional[str] = None,
    division: Optional[str] = None,
    semester: Optional[str] = None,
) -> Optional[Set[int]]:
    if not any([academic_year, division, semester]):
        return None
    q = db.query(Course.id).filter(Course.status == "active")
    if academic_year and academic_year.strip():
        q = q.filter(Course.academic_year.ilike(f"%{academic_year.strip()}%"))
    if division and division.strip():
        q = q.filter(Course.division.ilike(f"%{division.strip()}%"))
    if semester and semester.strip():
        q = q.filter(Course.semester.ilike(f"%{semester.strip()}%"))
    return {cid for (cid,) in q.all()}


# =========================================================================
# PART 1: DETAILED OVERALL CLASS PERFORMANCE REPORT DATA
# =========================================================================

def build_detailed_class_report_data(
    db: Session,
    *,
    generated_by: User,
    course_id: Optional[int] = None,
    student_id: Optional[int] = None,
    period: str = "monthly",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    assignment_id: Optional[int] = None,
    practical_id: Optional[int] = None,
    coding_test_id: Optional[int] = None,
    academic_year: Optional[str] = None,
    division: Optional[str] = None,
    semester: Optional[str] = None,
    roll_number: Optional[str] = None,
    activity_type: Optional[str] = None,
    submission_status: Optional[str] = None,
    allowed_student_ids: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """
    Build the complete 7+ sheet Class Performance Report dataset from real database records.
    """
    sync_all_overdue_penalties(db)
    db.commit()

    # Optional course metadata filters (academic_year / division / semester)
    meta_cids = _filter_course_ids_by_meta(
        db, academic_year=academic_year, division=division, semester=semester
    )
    if meta_cids is not None and course_id is None:
        meta_sids = {
            uid
            for (uid,) in db.query(CourseMembership.user_id)
            .filter(
                CourseMembership.course_id.in_(meta_cids),
                CourseMembership.role == "student",
                CourseMembership.enrollment_status == "active",
            )
            .all()
        } if meta_cids else set()
        if allowed_student_ids is None:
            allowed_student_ids = sorted(meta_sids)
        else:
            allowed_student_ids = [sid for sid in allowed_student_ids if sid in meta_sids]

    # Reuse core class analytics for consistent XP, trends, attention flags, and date window
    base = build_class_analytics(
        db,
        period=period,
        start_date=start_date,
        end_date=end_date,
        student_id=student_id,
        assignment_id=assignment_id,
        practical_id=practical_id,
        coding_test_id=coding_test_id,
        course_id=course_id,
        academic_year=academic_year,
        division=division,
        roll_number=roll_number,
        activity_type=activity_type,
        allowed_student_ids=allowed_student_ids,
    )

    course_obj = db.query(Course).filter(Course.id == course_id).first() if course_id else None
    course_acts = get_course_activity_ids(db, course_id) if course_id else None

    comp_rows = base.get("student_comparison", [])
    sids = [r["student_id"] for r in comp_rows]
    comp_by_sid = {r["student_id"]: r for r in comp_rows}
    stu_meta = _resolve_student_course_meta(db, sids, course_obj)
    roll_map = get_student_roll_map(db, sids, course_id=course_id)
    users_map = {u.id: u for u in db.query(User).filter(User.id.in_(sids)).all()} if sids else {}

    # Load scoped activities
    include_tests = not activity_type or activity_type == "coding_test"
    include_asgns = not activity_type or activity_type == "assignment"
    include_pracs = not activity_type or activity_type == "practical"

    test_q = db.query(CodingTest).filter(CodingTest.archived_at.is_(None))
    if course_acts is not None:
        test_q = test_q.filter(CodingTest.id.in_(course_acts["coding_test"])) if course_acts["coding_test"] else test_q.filter(CodingTest.id == -1)
    if coding_test_id:
        test_q = test_q.filter(CodingTest.id == coding_test_id)
    tests = test_q.order_by(CodingTest.created_at.asc()).all() if include_tests else []
    test_ids = [t.id for t in tests]

    asgn_q = db.query(Assignment).filter(Assignment.archived_at.is_(None))
    if course_acts is not None:
        asgn_q = asgn_q.filter(Assignment.id.in_(course_acts["assignment"])) if course_acts["assignment"] else asgn_q.filter(Assignment.id == -1)
    if assignment_id:
        asgn_q = asgn_q.filter(Assignment.id == assignment_id)
    assignments = asgn_q.order_by(Assignment.created_at.asc()).all() if include_asgns else []
    asgn_ids = [a.id for a in assignments]

    prac_q = db.query(AcademicPractical).filter(AcademicPractical.archived_at.is_(None))
    if course_acts is not None:
        prac_q = prac_q.filter(AcademicPractical.id.in_(course_acts["practical"])) if course_acts["practical"] else prac_q.filter(AcademicPractical.id == -1)
    if practical_id:
        prac_q = prac_q.filter(AcademicPractical.id == practical_id)
    practicals = prac_q.order_by(AcademicPractical.practical_number.asc()).all() if include_pracs else []
    prac_ids = [p.id for p in practicals]

    # Batch-load activity details & student records
    test_max: Dict[int, float] = {}
    if test_ids:
        tp_sum: Dict[int, float] = defaultdict(float)
        for ctp in db.query(CodingTestProblem).filter(CodingTestProblem.coding_test_id.in_(test_ids)).all():
            tp_sum[ctp.coding_test_id] += float(ctp.marks or 10.0)
        for tid in test_ids:
            test_max[tid] = round(tp_sum.get(tid, 10.0), 2)

    asgn_max: Dict[int, float] = {}
    asgn_req_pids: Dict[int, Set[int]] = defaultdict(set)
    if asgn_ids:
        ap_sum: Dict[int, float] = defaultdict(float)
        for ap in db.query(AssignmentProblem).filter(AssignmentProblem.assignment_id.in_(asgn_ids)).all():
            ap_sum[ap.assignment_id] += float(ap.marks or 10.0)
            asgn_req_pids[ap.assignment_id].add(ap.problem_id)
        for aid in asgn_ids:
            asgn_max[aid] = round(ap_sum.get(aid, 10.0), 2)

    cts_map: Dict[Tuple[int, int], CodingTestStudent] = {}
    if test_ids and sids:
        for c in db.query(CodingTestStudent).filter(
            CodingTestStudent.coding_test_id.in_(test_ids), CodingTestStudent.student_id.in_(sids)
        ).all():
            cts_map[(c.coding_test_id, c.student_id)] = c

    asgn_stu_map: Dict[Tuple[int, int], AssignmentStudent] = {}
    if asgn_ids and sids:
        for a in db.query(AssignmentStudent).filter(
            AssignmentStudent.assignment_id.in_(asgn_ids), AssignmentStudent.student_id.in_(sids)
        ).all():
            asgn_stu_map[(a.assignment_id, a.student_id)] = a

    prac_stu_map: Dict[Tuple[int, int], AcademicPracticalStudent] = {}
    if prac_ids and sids:
        for p in db.query(AcademicPracticalStudent).filter(
            AcademicPracticalStudent.practical_id.in_(prac_ids), AcademicPracticalStudent.student_id.in_(sids)
        ).all():
            prac_stu_map[(p.practical_id, p.student_id)] = p

    # Submissions for scoped students
    subs: List[Submission] = (
        db.query(Submission).filter(Submission.user_id.in_(sids)).all() if sids else []
    )
    test_subs_by_key: Dict[Tuple[int, int], List[Submission]] = defaultdict(list)
    asgn_subs_by_key: Dict[Tuple[int, int], List[Submission]] = defaultdict(list)
    for s in subs:
        if s.submission_type == "coding_test" and s.coding_test_id:
            test_subs_by_key[(s.coding_test_id, s.user_id)].append(s)
        elif s.submission_type == "assignment" and s.assignment_id:
            asgn_subs_by_key[(s.assignment_id, s.user_id)].append(s)

    # Penalties for scoped students (and scoped course if set)
    pen_rows_db: List[StudentPenalty] = (
        db.query(StudentPenalty)
        .filter(StudentPenalty.student_id.in_(sids), StudentPenalty.status != "cleared")
        .order_by(desc(StudentPenalty.first_applied_at))
        .all()
        if sids
        else []
    )
    if course_acts is not None:
        pen_rows_db = [
            p for p in pen_rows_db
            if (
                (p.activity_type == "assignment" and p.activity_id in course_acts["assignment"])
                or (p.activity_type == "practical" and p.activity_id in course_acts["practical"])
                or (p.activity_type == "coding_test" and p.activity_id in course_acts["coding_test"])
            )
        ]
    pen_titles = resolve_activity_titles(db, pen_rows_db)
    pen_by_key = {(p.activity_type, p.activity_id, p.student_id): p for p in pen_rows_db}
    pens_by_stu: Dict[int, List[StudentPenalty]] = defaultdict(list)
    for p in pen_rows_db:
        pens_by_stu[p.student_id].append(p)

    now = datetime.utcnow()
    norm_sub_filter = (submission_status or "").strip().lower()

    # Build Sheet 3 (Coding Test Summary), Sheet 4 (Assignment Summary), Sheet 5 (Practical Summary), Sheet 8 (Missing)
    coding_test_rows: List[Dict[str, Any]] = []
    assignment_rows: List[Dict[str, Any]] = []
    practical_rows: List[Dict[str, Any]] = []
    detailed_activity_rows: List[Dict[str, Any]] = []
    missing_submissions: List[Dict[str, Any]] = []

    # Per-student tallies for Sheet 2 (25 columns)
    stu_t_assigned: Dict[int, int] = defaultdict(int)
    stu_t_attempted: Dict[int, int] = defaultdict(int)
    stu_t_not_sub: Dict[int, int] = defaultdict(int)
    stu_t_marks: Dict[int, float] = defaultdict(float)
    stu_t_max: Dict[int, float] = defaultdict(float)

    stu_a_assigned: Dict[int, int] = defaultdict(int)
    stu_a_sub: Dict[int, int] = defaultdict(int)
    stu_a_pend: Dict[int, int] = defaultdict(int)
    stu_a_marks: Dict[int, float] = defaultdict(float)
    stu_a_max: Dict[int, float] = defaultdict(float)

    stu_p_assigned: Dict[int, int] = defaultdict(int)
    stu_p_sub: Dict[int, int] = defaultdict(int)
    stu_p_pend: Dict[int, int] = defaultdict(int)
    stu_p_marks: Dict[int, float] = defaultdict(float)
    stu_p_max: Dict[int, float] = defaultdict(float)
    stu_overdue: Dict[int, int] = defaultdict(int)
    stu_chrono_pcts: Dict[int, List[Tuple[datetime, float]]] = defaultdict(list)

    for t in tests:
        mx = test_max.get(t.id, 10.0)
        is_restricted = bool(getattr(t, "is_restricted_assignment", False))
        for sid in sids:
            stu = users_map[sid]
            rn = roll_map.get(sid, {}).get("roll_number") or "Unassigned"
            cts = cts_map.get((t.id, sid))
            if is_restricted and cts is None:
                continue  # Unassigned restricted coding test
            t_subs = test_subs_by_key.get((t.id, sid), [])
            sp = pen_by_key.get(("coding_test", t.id, sid))
            stu_t_assigned[sid] += 1

            attempted = bool(cts is not None or len(t_subs) > 0)
            submitted = bool(cts and cts.status in COMPLETED_TEST_STATUSES)
            evaluated = bool(submitted and (not t_subs or all(s.status in TERMINAL_STATUSES for s in t_subs)))

            if evaluated:
                st_label = "Evaluated"
            elif submitted:
                st_label = "Submitted"
            elif attempted and cts and cts.status != "not_started":
                st_label = "In Progress"
            else:
                st_label = "Not Attempted"

            if attempted and cts and cts.status != "not_started":
                stu_t_attempted[sid] += 1
            if not submitted:
                stu_t_not_sub[sid] += 1
                is_over = bool(t.end_time and now > _as_naive_utc(t.end_time))
                if is_over:
                    stu_overdue[sid] += 1
                missing_submissions.append({
                    "category": "Unsubmitted Coding Test",
                    "student_name": stu.name,
                    "roll_number": rn,
                    "email": stu.email,
                    "activity": t.title,
                    "deadline": t.end_time,
                    "status": "Overdue" if is_over else st_label,
                })

            orig_m = round(float(cts.score or 0.0), 2) if (cts and submitted) else None
            final_m = (
                round(float(sp.final_marks), 2)
                if (submitted and sp and not sp.excused and sp.final_marks is not None)
                else orig_m
            )
            if submitted and final_m is not None:
                stu_t_marks[sid] += final_m
                stu_t_max[sid] += mx
                if mx > 0:
                    stu_chrono_pcts[sid].append((_as_naive_utc(cts.submitted_at or t.created_at) or now, (final_m / mx) * 100.0))

            xp_earned = int(cts.xp_awarded_amount or 0) if (cts and cts.xp_awarded) else 0
            if norm_sub_filter and norm_sub_filter not in st_label.lower():
                continue
            coding_test_rows.append({
                "student_id": sid,
                "student_name": stu.name,
                "roll_number": rn,
                "test_id": t.id,
                "test_name": t.title,
                "status": st_label,
                "marks_obtained": final_m if submitted else "Not Submitted",
                "max_marks": mx,
                "percentage": round((final_m / mx) * 100.0, 1) if (submitted and final_m is not None and mx > 0) else "N/A",
                "xp_earned": xp_earned,
                "attempts": len(t_subs),
                "submitted_at": cts.submitted_at if cts else None,
            })
            detailed_activity_rows.append({
                "student_name": stu.name,
                "roll_number": rn,
                "activity_name": t.title,
                "activity_type": "Coding Test",
                "status": st_label,
                "marks": final_m if submitted else "Not Submitted",
                "max_marks": mx,
                "xp": xp_earned,
                "submitted_at": cts.submitted_at if cts else None,
            })

    for a in assignments:
        mx = asgn_max.get(a.id, 10.0)
        req_pids = asgn_req_pids.get(a.id, set())
        for sid in sids:
            ast = asgn_stu_map.get((a.id, sid))
            if not ast:
                continue  # Never treat unassigned assignments as incomplete!
            stu = users_map[sid]
            rn = roll_map.get(sid, {}).get("roll_number") or "Unassigned"
            a_subs = asgn_subs_by_key.get((a.id, sid), [])
            sp = pen_by_key.get(("assignment", a.id, sid))
            stu_a_assigned[sid] += 1

            sub_pids = {s.problem_id for s in a_subs if not req_pids or s.problem_id in req_pids}
            is_sub = (len(req_pids) > 0 and len(sub_pids) >= len(req_pids)) or (len(req_pids) == 0 and len(a_subs) > 0)
            latest_at = max((_as_naive_utc(s.submitted_at) for s in a_subs if s.submitted_at), default=None)
            is_late = bool(a.deadline and latest_at and latest_at > _as_naive_utc(a.deadline))

            if is_sub:
                stu_a_sub[sid] += 1
                st_label = "Late" if is_late else ("Evaluated" if all(s.status in TERMINAL_STATUSES for s in a_subs) else "Submitted")
                if is_late:
                    missing_submissions.append({
                        "category": "Late Assignment",
                        "student_name": stu.name,
                        "roll_number": rn,
                        "email": stu.email,
                        "activity": a.title,
                        "deadline": a.deadline,
                        "status": "Submitted Late",
                    })
            else:
                stu_a_pend[sid] += 1
                is_over = bool(a.deadline and now > _as_naive_utc(a.deadline))
                if is_over:
                    stu_overdue[sid] += 1
                st_label = "In Progress" if a_subs else "Pending"
                missing_submissions.append({
                    "category": "Pending Assignment",
                    "student_name": stu.name,
                    "roll_number": rn,
                    "email": stu.email,
                    "activity": a.title,
                    "deadline": a.deadline,
                    "status": "Overdue" if is_over else st_label,
                })

            best_p: Dict[int, float] = {}
            best_ratio: Dict[int, float] = {}
            for s in a_subs:
                if s.status in TERMINAL_STATUSES:
                    best_p[s.problem_id] = max(best_p.get(s.problem_id, 0.0), float(s.score or 0.0))
                    r = (min(1.0, s.passed_count / s.total_count) if (s.total_count and s.passed_count) else (1.0 if s.status == STATUS_ACCEPTED else 0.0))
                    best_ratio[s.problem_id] = max(best_ratio.get(s.problem_id, 0.0), r)
            orig_m = round(sum(best_p.values()), 2) if is_sub else None
            final_m = (
                round(float(sp.final_marks), 2)
                if (is_sub and sp and not sp.excused and sp.final_marks is not None)
                else orig_m
            )
            xp_e = int(round(sum(XP_PER_PROBLEM * r for r in best_ratio.values())))
            if is_sub and final_m is not None:
                stu_a_marks[sid] += final_m
                stu_a_max[sid] += mx
                if mx > 0:
                    stu_chrono_pcts[sid].append((latest_at or now, (final_m / mx) * 100.0))

            if norm_sub_filter and norm_sub_filter not in st_label.lower():
                continue
            assignment_rows.append({
                "assignment_id": a.id,
                "assignment_name": a.title,
                "student_name": stu.name,
                "roll_number": rn,
                "deadline": a.deadline,
                "submitted_at": latest_at,
                "status": st_label,
                "marks_obtained": final_m if is_sub else "Not Submitted",
                "max_marks": mx,
                "is_late": "Yes" if is_late else "No",
            })
            detailed_activity_rows.append({
                "student_name": stu.name,
                "roll_number": rn,
                "activity_name": a.title,
                "activity_type": "Assignment",
                "status": st_label,
                "marks": final_m if is_sub else "Not Submitted",
                "max_marks": mx,
                "xp": xp_e,
                "submitted_at": latest_at,
            })

    for prac in practicals:
        mx = round(float(prac.max_marks or 10.0), 2)
        for sid in sids:
            ps = prac_stu_map.get((prac.id, sid))
            if not ps:
                continue  # Never treat unassigned practicals as incomplete!
            stu = users_map[sid]
            rn = roll_map.get(sid, {}).get("roll_number") or "Unassigned"
            sp = pen_by_key.get(("practical", prac.id, sid))
            stu_p_assigned[sid] += 1

            st = ps.status or "Not Started"
            is_sub = st in COMPLETED_PRACTICAL_STATUSES
            is_late = st == "Late Submission" or bool(
                prac.deadline and ps.submitted_at and _as_naive_utc(ps.submitted_at) > _as_naive_utc(prac.deadline)
            )
            if is_sub:
                stu_p_sub[sid] += 1
                if is_late:
                    missing_submissions.append({
                        "category": "Late Practical",
                        "student_name": stu.name,
                        "roll_number": rn,
                        "email": stu.email,
                        "activity": f"Practical #{prac.practical_number}: {prac.title}",
                        "deadline": prac.deadline,
                        "status": "Late Submission",
                    })
            else:
                stu_p_pend[sid] += 1
                is_over = bool(prac.deadline and now > _as_naive_utc(prac.deadline))
                if is_over:
                    stu_overdue[sid] += 1
                missing_submissions.append({
                    "category": "Pending Practical",
                    "student_name": stu.name,
                    "roll_number": rn,
                    "email": stu.email,
                    "activity": f"Practical #{prac.practical_number}: {prac.title}",
                    "deadline": prac.deadline,
                    "status": "Overdue" if is_over else st,
                })

            orig_m = round(float(ps.marks_obtained), 2) if ps.marks_obtained is not None else None
            final_m = (
                round(float(sp.final_marks), 2)
                if (orig_m is not None and sp and not sp.excused and sp.final_marks is not None)
                else orig_m
            )
            xp_e = int(round((final_m / mx) * XP_PER_PROBLEM)) if (final_m is not None and mx > 0) else 0
            if final_m is not None:
                stu_p_marks[sid] += final_m
                stu_p_max[sid] += mx
                if mx > 0:
                    stu_chrono_pcts[sid].append((_as_naive_utc(ps.submitted_at or prac.created_at) or now, (final_m / mx) * 100.0))

            if norm_sub_filter and norm_sub_filter not in st.lower():
                continue
            practical_rows.append({
                "practical_number": prac.practical_number,
                "practical_name": prac.title,
                "subject": prac.subject_name,
                "student_name": stu.name,
                "roll_number": rn,
                "deadline": prac.deadline,
                "submitted_at": ps.submitted_at,
                "status": st,
                "marks_obtained": final_m if final_m is not None else ("Not Evaluated" if is_sub else "Not Submitted"),
                "max_marks": mx,
                "teacher_remarks": ps.teacher_feedback or "",
            })
            detailed_activity_rows.append({
                "student_name": stu.name,
                "roll_number": rn,
                "activity_name": f"Practical #{prac.practical_number}: {prac.title}",
                "activity_type": "Practical",
                "status": st,
                "marks": final_m if final_m is not None else ("Not Evaluated" if is_sub else "Not Submitted"),
                "max_marks": mx,
                "xp": xp_e,
                "submitted_at": ps.submitted_at,
            })

    # Sheet 2: 25-column Student-Wise Performance (one row per student)
    student_rows: List[Dict[str, Any]] = []
    weighted_class_pcts: List[float] = []
    total_assigned_all = 0
    total_completed_all = 0
    for sid in sids:
        stu = users_map[sid]
        c = comp_by_sid[sid]
        m = stu_meta[sid]
        t_asg, t_att, t_not = stu_t_assigned[sid], stu_t_attempted[sid], stu_t_not_sub[sid]
        t_sub = max(0, t_asg - t_not)
        t_comp_pct = round((t_sub / t_asg) * 100.0, 1) if t_asg > 0 else 0.0
        t_tot_m = round(stu_t_marks[sid], 2)
        t_avg_m = round(t_tot_m / t_sub, 2) if t_sub > 0 else 0.0

        a_asg, a_sub, a_pend = stu_a_assigned[sid], stu_a_sub[sid], stu_a_pend[sid]
        p_asg, p_sub, p_pend = stu_p_assigned[sid], stu_p_sub[sid], stu_p_pend[sid]

        tot_asg = t_asg + a_asg + p_asg
        tot_done = t_sub + a_sub + p_sub
        total_assigned_all += tot_asg
        total_completed_all += tot_done
        comp_pct = round((tot_done / tot_asg) * 100.0, 1) if tot_asg > 0 else 100.0

        # Weighted academic performance = sum(marks obtained) / sum(max marks)
        tot_marks_obt = stu_t_marks[sid] + stu_a_marks[sid] + stu_p_marks[sid]
        tot_marks_max = stu_t_max[sid] + stu_a_max[sid] + stu_p_max[sid]
        weighted_pct = round((tot_marks_obt / tot_marks_max) * 100.0, 1) if tot_marks_max > 0 else None
        if weighted_pct is not None:
            weighted_class_pcts.append(weighted_pct)

        s_pens = pens_by_stu.get(sid, [])
        exc_cnt = sum(1 for p in s_pens if p.excused)
        non_exc_cnt = sum(1 for p in s_pens if not p.excused)
        acad_status = classify_academic_status(weighted_pct, comp_pct, tot_asg)

        rn = roll_map.get(sid, {}).get("roll_number") or "Unassigned"
        tot_pend = t_not + a_pend + p_pend
        chrono_sorted = [pct for _, pct in sorted(stu_chrono_pcts.get(sid, []), key=lambda x: x[0])]
        trend_lbl = classify_performance_trend(chrono_sorted)
        t_pct_avg = round((stu_t_marks[sid] / stu_t_max[sid]) * 100.0, 1) if stu_t_max[sid] > 0 else None
        strengths_txt, improvements_txt = _derive_student_strengths_and_improvements(
            t_asg=t_asg,
            t_sub=t_sub,
            t_pct_avg=t_pct_avg,
            a_asg=a_asg,
            a_sub=a_sub,
            p_asg=p_asg,
            p_sub=p_sub,
            coding_accuracy=c.get("accuracy", 0.0),
            weighted_pct=weighted_pct,
            last_active=c.get("last_active"),
            now=now,
        )
        div_val = (m["division"] or "").strip()
        cname_val = (m["course_name"] or "").strip()
        class_div_label = (
            cname_val
            if (not div_val or div_val in ("N/A", "All") or f"div {div_val.lower()}" in cname_val.lower())
            else f"{cname_val} - Div {div_val}"
        )

        student_rows.append({
            "student_id": f"STU-{sid:04d}",
            "roll_number": rn,
            "raw_student_id": sid,
            "student_name": stu.name,
            "email": stu.email,
            "department": m["department"],
            "academic_year": m["academic_year"],
            "division": m["division"],
            "class_division": class_div_label,
            "tests_assigned": t_asg,
            "tests_submitted": t_sub,
            "tests_attempted": t_att,
            "tests_not_submitted": t_not,
            "test_completion_pct": t_comp_pct,
            "test_total_marks": t_tot_m,
            "test_avg_marks": t_avg_m,
            "total_xp": c["xp"],
            "coding_accuracy": c.get("accuracy", 0.0),
            "assignments_assigned": a_asg,
            "assignments_submitted": a_sub,
            "assignments_pending": a_pend,
            "practicals_assigned": p_asg,
            "practicals_submitted": p_sub,
            "practicals_pending": p_pend,
            "total_assigned": tot_asg,
            "total_submitted": tot_done,
            "total_pending": tot_pend,
            "overdue_activities": stu_overdue[sid],
            "total_marks_obtained": round(tot_marks_obt, 2),
            "total_max_marks": round(tot_marks_max, 2),
            "marks_display": f"{round(tot_marks_obt, 1):g} / {round(tot_marks_max, 1):g}",
            "avg_academic_performance": weighted_pct if weighted_pct is not None else 0.0,
            "performance_trend": trend_lbl,
            "strengths": strengths_txt,
            "areas_for_improvement": improvements_txt,
            "total_penalties": len(s_pens),
            "excused_penalties": exc_cnt,
            "non_excused_penalties": non_exc_cnt,
            "last_activity_date": c["last_active"],
            "overall_academic_status": acad_status,
            "completion_pct": comp_pct,
            "problems_solved": c["problems_solved"],
        })

    # Sheet 6: Penalty Summary
    penalty_rows: List[Dict[str, Any]] = []
    penalty_dist: Dict[str, int] = defaultdict(int)
    for p in pen_rows_db:
        stu = users_map.get(p.student_id)
        p_type = "Missed Deadline" if p.status == "missed" else f"Late ({p.periods_late} period)"
        penalty_dist["Excused" if p.excused else ("Missed" if p.status == "missed" else "Late")] += 1
        penalty_rows.append({
            "penalty_id": p.id,
            "student_name": stu.name if stu else f"Student #{p.student_id}",
            "activity": pen_titles.get((p.activity_type, p.activity_id), f"{p.activity_type} #{p.activity_id}"),
            "penalty_reason": f"{p.activity_type.replace('_', ' ').title()} {p.status} ({p.late_minutes} min late)" if p.status == "late" else f"Missed {p.activity_type.replace('_', ' ')} deadline",
            "penalty_type": p_type,
            "penalty_date": p.effective_at or p.first_applied_at,
            "marks_deducted": 0.0 if p.excused else round(float(p.penalty_marks or 0.0), 2),
            "xp_deduction": 0 if p.excused else int(p.xp_deduction or 0),
            "excused_status": "Excused" if p.excused else "Non-Excused",
            "teacher_remarks": p.excuse_reason or "",
        })

    # Sheet 7: Leaderboard
    leaderboard_rows = sorted(
        student_rows,
        key=lambda r: (r["total_xp"], r["avg_academic_performance"], r["problems_solved"]),
        reverse=True,
    )
    leaderboard_out = [
        {
            "rank": idx,
            "student_name": r["student_name"],
            "email": r["email"],
            "xp_earned": r["total_xp"],
            "problems_solved": r["problems_solved"],
            "coding_performance_pct": r["avg_academic_performance"],
            "academic_completion_pct": r["completion_pct"],
            "status": r["overall_academic_status"],
        }
        for idx, r in enumerate(leaderboard_rows, start=1)
    ]

    overall_sub_pct = round((total_completed_all / total_assigned_all) * 100.0, 1) if total_assigned_all > 0 else 0.0
    avg_class_perf = round(sum(weighted_class_pcts) / len(weighted_class_pcts), 1) if weighted_class_pcts else 0.0
    total_xp_dist = sum(r["total_xp"] for r in student_rows)

    # Deduplicate students requiring attention and combine unique reasons per student
    attn_grouped: Dict[str, List[str]] = {}
    attn_order: List[str] = []
    for r in base.get("students_needing_attention", []):
        name_key = (r.get("name") or f"Student #{r.get('student_id')}").strip()
        if name_key not in attn_grouped:
            attn_grouped[name_key] = []
            attn_order.append(name_key)
        for reason in r.get("reasons", []):
            if reason and reason not in attn_grouped[name_key]:
                attn_grouped[name_key].append(reason)
    dedup_attention = [
        f"{nm} ({'; '.join(attn_grouped[nm])})"
        for nm in attn_order[:15]
    ]

    return {
        "kind": "class",
        "course": base.get("course"),
        "metadata": {
            "institution": INSTITUTION_NAME,
            "department": course_obj.department if course_obj else (academic_year or "All Authorized Courses"),
            "course_name": course_obj.name if course_obj else "All Authorized Courses",
            "academic_year": course_obj.academic_year if course_obj else (academic_year or "All"),
            "division": course_obj.division if course_obj else (division or "All"),
            "academic_session": course_obj.academic_session if course_obj else "Current Session",
            "generated_by": f"{generated_by.name} ({generated_by.role})",
            "generated_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
            "date_range": f"{base['start_date']} to {base['end_date']} ({base['period']})",
            "status_note": f"Progress categories (not university grades): >= {THRESHOLD_EXCELLENT}% Excellent, >= {THRESHOLD_GOOD}% Good, >= {THRESHOLD_AVERAGE}% Average.",
        },
        "overview": {
            "total_students": len(student_rows),
            "total_assignments": len(assignments),
            "total_practicals": len(practicals),
            "total_coding_tests": len(tests),
            "overall_submission_pct": overall_sub_pct,
            "average_class_performance": avg_class_perf,
            "total_xp_distributed": total_xp_dist,
            "total_penalties": len(penalty_rows),
            "top_performers": [f"{r['student_name']} ({r['total_xp']} XP, {r['avg_academic_performance']}%)" for r in leaderboard_rows[:5]],
            "students_requiring_attention": dedup_attention,
        },
        "student_rows": student_rows,
        "detailed_activity_rows": detailed_activity_rows,
        "coding_test_rows": coding_test_rows,
        "assignment_rows": assignment_rows,
        "practical_rows": practical_rows,
        "penalty_rows": penalty_rows,
        "leaderboard_rows": leaderboard_out,
        "missing_submissions": missing_submissions,
        "weekly_progress": base.get("weekly_progress", []),
        "monthly_progress": base.get("monthly_progress", []),
        "xp_distribution": base.get("xp_distribution", []),
        "penalty_distribution": [{"label": k, "count": v} for k, v in penalty_dist.items()],
    }


# =========================================================================
# PART 2: DETAILED INDIVIDUAL STUDENT PERFORMANCE REPORT DATA
# =========================================================================

def build_detailed_student_report_data(
    db: Session,
    *,
    student: User,
    generated_by: User,
    course_id: Optional[int] = None,
    period: str = "monthly",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    activity_type: Optional[str] = None,
    submission_status: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Build the complete multi-sheet Individual Student Detailed Performance Report dataset.
    Calculates mathematically exact weighted average (total marks obtained / total max marks)
    and never fabricates 0 marks for unsubmitted tests.
    """
    base = build_student_analytics(
        db,
        student,
        period=period,
        start_date=start_date,
        end_date=end_date,
        include_activity_records=True,
        course_id=course_id,
    )
    course_obj = db.query(Course).filter(Course.id == course_id).first() if course_id else None
    course_acts = get_course_activity_ids(db, course_id) if course_id else None
    stu_meta = _resolve_student_course_meta(db, [student.id], course_obj)[student.id]

    include_tests = not activity_type or activity_type == "coding_test"
    include_asgns = not activity_type or activity_type == "assignment"
    include_pracs = not activity_type or activity_type == "practical"
    norm_sub_filter = (submission_status or "").strip().lower()

    # Load scoped submissions for attempt counts & timestamps
    all_subs = db.query(Submission).filter(Submission.user_id == student.id).order_by(Submission.submitted_at.asc()).all()
    test_subs: Dict[int, List[Submission]] = defaultdict(list)
    asgn_subs: Dict[int, List[Submission]] = defaultdict(list)
    for s in all_subs:
        if s.submission_type == "coding_test" and s.coding_test_id:
            test_subs[s.coding_test_id].append(s)
        elif s.submission_type == "assignment" and s.assignment_id:
            asgn_subs[s.assignment_id].append(s)

    # Penalties map
    pens_db = (
        db.query(StudentPenalty)
        .filter(StudentPenalty.student_id == student.id, StudentPenalty.status != "cleared")
        .order_by(desc(StudentPenalty.first_applied_at))
        .all()
    )
    if course_acts is not None:
        pens_db = [
            p for p in pens_db
            if (
                (p.activity_type == "assignment" and p.activity_id in course_acts["assignment"])
                or (p.activity_type == "practical" and p.activity_id in course_acts["practical"])
                or (p.activity_type == "coding_test" and p.activity_id in course_acts["coding_test"])
            )
        ]
    pen_titles = resolve_activity_titles(db, pens_db)
    pen_map = {(p.activity_type, p.activity_id): p for p in pens_db}

    # B. Coding Test Performance (all 18 required columns)
    test_q = db.query(CodingTest).filter(CodingTest.archived_at.is_(None))
    if course_acts is not None:
        test_q = test_q.filter(CodingTest.id.in_(course_acts["coding_test"])) if course_acts["coding_test"] else test_q.filter(CodingTest.id == -1)
    tests = test_q.order_by(CodingTest.created_at.asc()).all() if include_tests else []
    cts_map = {
        c.coding_test_id: c
        for c in db.query(CodingTestStudent).filter(CodingTestStudent.student_id == student.id).all()
    }

    coding_tests_out: List[Dict[str, Any]] = []
    chronological_scores: List[Tuple[datetime, float]] = []
    total_marks_obt = 0.0
    total_marks_max = 0.0
    total_assigned = 0
    total_completed = 0

    for t in tests:
        cts = cts_map.get(t.id)
        if getattr(t, "is_restricted_assignment", False) and cts is None:
            continue
        total_assigned += 1
        mx = round(sum(float(ctp.marks or 10.0) for ctp in t.problems), 2) or 10.0
        t_subs_list = test_subs.get(t.id, [])
        sp = pen_map.get(("coding_test", t.id))

        attempted = bool((cts is not None and cts.status != "not_started") or len(t_subs_list) > 0)
        submitted = bool(cts and cts.status in COMPLETED_TEST_STATUSES)
        evaluated = bool(submitted and (not t_subs_list or all(s.status in TERMINAL_STATUSES for s in t_subs_list)))

        if evaluated:
            st_label = "Evaluated"
            total_completed += 1
        elif submitted:
            st_label = "Submitted"
            total_completed += 1
        elif attempted:
            st_label = "Attempted (Not Submitted)"
        else:
            st_label = "Not Attempted"

        orig_m = round(float(cts.score or 0.0), 2) if (cts and submitted) else None
        final_m = (
            round(float(sp.final_marks), 2)
            if (submitted and sp and not sp.excused and sp.final_marks is not None)
            else orig_m
        )
        pct = round((final_m / mx) * 100.0, 2) if (submitted and final_m is not None and mx > 0) else None
        if submitted and final_m is not None:
            total_marks_obt += final_m
            total_marks_max += mx
            if cts and cts.submitted_at and pct is not None:
                chronological_scores.append((_as_naive_utc(cts.submitted_at), pct))

        # Average score across historical attempts for this test
        eval_attempt_scores = [float(s.score or 0.0) for s in t_subs_list if s.status in TERMINAL_STATUSES]
        avg_attempt_perf = round(sum(eval_attempt_scores) / len(eval_attempt_scores), 2) if eval_attempt_scores else "N/A"

        if norm_sub_filter and norm_sub_filter not in st_label.lower():
            continue
        coding_tests_out.append({
            "test_name": t.title,
            "test_id": t.id,
            "assigned_date": t.created_at,
            "start_date": t.start_time,
            "deadline": t.end_time,
            "submission_date": cts.submitted_at if cts else None,
            "attempted": "Yes" if attempted else "No",
            "submission_status": st_label,
            "marks_obtained": final_m if submitted else "Not Submitted",
            "max_marks": mx,
            "percentage": f"{pct}%" if pct is not None else "Not Submitted",
            "xp_earned": int(cts.xp_awarded_amount or 0) if (cts and cts.xp_awarded) else 0,
            "attempts": len(t_subs_list),
            "avg_performance": avg_attempt_perf,
            "penalty_received": "Yes" if (sp and not sp.excused) else ("Excused" if sp else "No"),
            "penalty_reason": (f"{sp.status.title()} ({sp.penalty_percent}%)" if sp else "None"),
            "excused_status": ("Excused" if sp.excused else "Non-Excused") if sp else "N/A",
            "teacher_feedback": sp.excuse_reason if (sp and sp.excuse_reason) else "",
        })

    # C. Assignment Performance (11 required columns)
    asgn_q = (
        db.query(AssignmentStudent, Assignment)
        .join(Assignment, Assignment.id == AssignmentStudent.assignment_id)
        .filter(AssignmentStudent.student_id == student.id, Assignment.archived_at.is_(None))
    )
    if course_acts is not None:
        asgn_q = asgn_q.filter(Assignment.id.in_(course_acts["assignment"])) if course_acts["assignment"] else asgn_q.filter(Assignment.id == -1)
    asgn_rows_db = asgn_q.order_by(Assignment.created_at.asc()).all() if include_asgns else []

    assignments_out: List[Dict[str, Any]] = []
    for ast, a in asgn_rows_db:
        total_assigned += 1
        req_pids = {ap.problem_id for ap in a.problems}
        mx = round(sum(float(ap.marks or 10.0) for ap in a.problems), 2) or 10.0
        a_subs_list = asgn_subs.get(a.id, [])
        sp = pen_map.get(("assignment", a.id))

        sub_pids = {s.problem_id for s in a_subs_list if not req_pids or s.problem_id in req_pids}
        is_sub = (len(req_pids) > 0 and len(sub_pids) >= len(req_pids)) or (len(req_pids) == 0 and len(a_subs_list) > 0)
        latest_at = max((_as_naive_utc(s.submitted_at) for s in a_subs_list if s.submitted_at), default=None)
        is_late = bool(a.deadline and latest_at and latest_at > _as_naive_utc(a.deadline))

        if is_sub:
            total_completed += 1
            st_label = "Evaluated" if all(s.status in TERMINAL_STATUSES for s in a_subs_list) else "Submitted"
        else:
            st_label = "In Progress" if a_subs_list else "Not Submitted"

        best_p: Dict[int, float] = {}
        best_ratio: Dict[int, float] = {}
        for s in a_subs_list:
            if s.status in TERMINAL_STATUSES:
                best_p[s.problem_id] = max(best_p.get(s.problem_id, 0.0), float(s.score or 0.0))
                r = (min(1.0, s.passed_count / s.total_count) if (s.total_count and s.passed_count) else (1.0 if s.status == STATUS_ACCEPTED else 0.0))
                best_ratio[s.problem_id] = max(best_ratio.get(s.problem_id, 0.0), r)

        orig_m = round(sum(best_p.values()), 2) if is_sub else None
        final_m = (
            round(float(sp.final_marks), 2)
            if (is_sub and sp and not sp.excused and sp.final_marks is not None)
            else orig_m
        )
        xp_earned = int(round(sum(XP_PER_PROBLEM * r for r in best_ratio.values())))
        if is_sub and final_m is not None:
            total_marks_obt += final_m
            total_marks_max += mx
            if latest_at and mx > 0:
                chronological_scores.append((latest_at, round((final_m / mx) * 100.0, 2)))

        if norm_sub_filter and norm_sub_filter not in st_label.lower():
            continue
        assignments_out.append({
            "assignment_name": a.title,
            "assignment_id": a.id,
            "assigned_date": ast.assigned_at or a.created_at,
            "deadline": a.deadline,
            "submission_date": latest_at,
            "submission_status": st_label,
            "marks_obtained": final_m if is_sub else "Not Submitted",
            "max_marks": mx,
            "xp_earned": xp_earned,
            "late_status": "Late" if is_late else ("On Time" if is_sub else "N/A"),
            "teacher_feedback": sp.excuse_reason if (sp and sp.excuse_reason) else "",
        })

    # D. Practical Performance (11 required columns)
    prac_q = (
        db.query(AcademicPracticalStudent, AcademicPractical)
        .join(AcademicPractical, AcademicPractical.id == AcademicPracticalStudent.practical_id)
        .filter(AcademicPracticalStudent.student_id == student.id, AcademicPractical.archived_at.is_(None))
    )
    if course_acts is not None:
        prac_q = prac_q.filter(AcademicPractical.id.in_(course_acts["practical"])) if course_acts["practical"] else prac_q.filter(AcademicPractical.id == -1)
    prac_rows_db = prac_q.order_by(AcademicPractical.practical_number.asc()).all() if include_pracs else []

    practicals_out: List[Dict[str, Any]] = []
    for ps, p in prac_rows_db:
        total_assigned += 1
        mx = round(float(p.max_marks or 10.0), 2)
        sp = pen_map.get(("practical", p.id))
        st = ps.status or "Not Started"
        is_sub = st in COMPLETED_PRACTICAL_STATUSES
        is_late = st == "Late Submission" or bool(
            p.deadline and ps.submitted_at and _as_naive_utc(ps.submitted_at) > _as_naive_utc(p.deadline)
        )
        if is_sub:
            total_completed += 1

        orig_m = round(float(ps.marks_obtained), 2) if ps.marks_obtained is not None else None
        final_m = (
            round(float(sp.final_marks), 2)
            if (orig_m is not None and sp and not sp.excused and sp.final_marks is not None)
            else orig_m
        )
        if final_m is not None:
            total_marks_obt += final_m
            total_marks_max += mx
            if ps.submitted_at and mx > 0:
                chronological_scores.append((_as_naive_utc(ps.submitted_at), round((final_m / mx) * 100.0, 2)))

        if norm_sub_filter and norm_sub_filter not in st.lower():
            continue
        practicals_out.append({
            "practical_number": p.practical_number,
            "practical_name": p.title,
            "assigned_date": ps.assigned_at or p.created_at,
            "deadline": p.deadline,
            "submission_date": ps.submitted_at,
            "submission_status": st,
            "marks_obtained": final_m if final_m is not None else ("Not Evaluated" if is_sub else "Not Submitted"),
            "max_marks": mx,
            "xp_earned": int(round((final_m / mx) * XP_PER_PROBLEM)) if (final_m is not None and mx > 0) else 0,
            "late_status": "Late" if is_late else ("On Time" if is_sub else "N/A"),
            "teacher_remarks": ps.teacher_feedback or "",
        })

    # E. Penalty History (8 required columns)
    penalties_out = [
        {
            "penalty_id": p.id,
            "date": p.effective_at or p.first_applied_at,
            "activity": pen_titles.get((p.activity_type, p.activity_id), f"{p.activity_type} #{p.activity_id}"),
            "reason": f"{p.status.title()} ({p.late_minutes} min late, {p.penalty_percent}%)" if p.status == "late" else "Missed Deadline",
            "marks_deducted": 0.0 if p.excused else round(float(p.penalty_marks or 0.0), 2),
            "xp_deducted": 0 if p.excused else int(p.xp_deduction or 0),
            "penalty_status": "Excused" if p.excused else "Non-Excused",
            "excuse_date": p.excused_at,
            "teacher_remarks": p.excuse_reason or "",
        }
        for p in pens_db
    ]

    # F. Individual Performance Summary (Weighted Marks % + Trend)
    pending_cnt = max(0, total_assigned - total_completed)
    comp_pct = round((total_completed / total_assigned) * 100.0, 1) if total_assigned > 0 else 0.0
    weighted_avg_pct = round((total_marks_obt / total_marks_max) * 100.0, 2) if total_marks_max > 0 else None
    chronological_scores.sort(key=lambda x: x[0])
    trend_label = classify_performance_trend([sc for _, sc in chronological_scores])

    excused_cnt = sum(1 for p in pens_db if p.excused)
    non_excused_cnt = sum(1 for p in pens_db if not p.excused)
    acad_status = classify_academic_status(weighted_avg_pct, comp_pct, total_assigned)

    roll_info = get_student_roll_map(db, [student.id], course_id=course_id).get(student.id, {})
    return {
        "kind": "student",
        "course": base.get("course"),
        "student": base["student"],
        "profile": {
            "student_name": student.name,
            "roll_number": roll_info.get("roll_number") or "Unassigned",
            "student_id": f"STU-{student.id:04d}",
            "email": student.email,
            "department": stu_meta["department"],
            "academic_year": stu_meta["academic_year"],
            "division": stu_meta["division"],
            "course_name": stu_meta["course_name"],
            "academic_session": stu_meta["academic_session"],
            "generated_by": f"{generated_by.name} ({generated_by.role})",
            "generated_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
            "date_range": f"{base['start_date']} to {base['end_date']} ({base['period']})",
            "institution": INSTITUTION_NAME,
        },
        "summary": {
            "total_assigned_activities": total_assigned,
            "completed_activities": total_completed,
            "pending_activities": pending_cnt,
            "completion_pct": comp_pct,
            "total_marks_obtained": round(total_marks_obt, 2),
            "total_max_marks": round(total_marks_max, 2),
            "weighted_avg_marks_pct": weighted_avg_pct if weighted_avg_pct is not None else 0.0,
            "total_xp_earned": base["summary"]["total_xp"],
            "xp_deducted": base["summary"]["xp_deducted"],
            "coding_accuracy": base["summary"]["coding_accuracy"],
            "current_streak": base["summary"]["current_streak"],
            "total_penalties": len(pens_db),
            "excused_penalties": excused_cnt,
            "non_excused_penalties": non_excused_cnt,
            "academic_status": acad_status,
            "performance_trend": trend_label,
            "strengths": base.get("strengths", []),
            "weaknesses": base.get("weaknesses", []),
        },
        "coding_tests": coding_tests_out,
        "assignments": assignments_out,
        "practicals": practicals_out,
        "penalties": penalties_out,
        "topic_performance": base.get("topic_performance", []),
        "weekly_progress": base.get("weekly_progress", []),
        "monthly_progress": base.get("monthly_progress", []),
    }
