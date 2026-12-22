"""Phase 12 modular router: Leaderboard & Role-Based Dashboard Analytics."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import desc, func
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_roles, require_teacher
from app.database import get_db
from app.grading.worker import STATUS_ACCEPTED, TERMINAL_STATUSES
from app.services.penalties import get_student_xp_penalty_total, sync_all_overdue_penalties
from app.services.analytics_service import _compute_batch_xp, build_class_analytics, build_student_analytics
from app.services.courses import (
    compute_course_xp_and_leaderboard,
    get_teacher_scoped_student_ids,
    require_course_member,
)
from app.services.roll_numbers import get_student_roll_map, roll_number_sort_key
from app.models import (
    Assignment,
    AssignmentStudent,
    CodingTest,
    CodingTestStudent,
    Problem,
    Submission,
    User,
)
from app.schemas import (
    LeaderboardEntry,
    StudentOverview,
    StudentProgress,
    TeacherOverview,
)

router = APIRouter(tags=["Analytics & Dashboards"])

COMPLETED_TEST_STATUSES = ("submitted", "completed")
XP_PER_PROBLEM = 10.0


def compute_student_xp_and_stats(stu_id: int, db: Session) -> dict:
    """
    Compute a student's XP and progress metrics deterministically from actual
    evaluated submissions and completed coding tests in the database.
    """
    eval_subs = (
        db.query(Submission)
        .filter(
            Submission.user_id == stu_id,
            Submission.status.in_(TERMINAL_STATUSES),
        )
        .all()
    )

    best_practice_ratio: dict[int, float] = {}
    best_test_score_by_prob: dict[tuple[int, int], float] = {}
    solved_problems: set[int] = set()

    for s in eval_subs:
        if s.status == STATUS_ACCEPTED:
            solved_problems.add(s.problem_id)

        if s.submission_type == "coding_test" and s.coding_test_id:
            key = (s.coding_test_id, s.problem_id)
            score_val = float(s.score or 0.0)
            if score_val > best_test_score_by_prob.get(key, 0.0):
                best_test_score_by_prob[key] = score_val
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

    eval_score_per_test: dict[int, float] = defaultdict(float)
    for (tid, _pid), sc in best_test_score_by_prob.items():
        eval_score_per_test[tid] += sc

    completed_test_rows = (
        db.query(CodingTestStudent)
        .filter(
            CodingTestStudent.student_id == stu_id,
            CodingTestStudent.status.in_(COMPLETED_TEST_STATUSES),
        )
        .all()
    )

    awarded_test_xp_by_test: dict[int, float] = {}
    for tid, sc in eval_score_per_test.items():
        awarded_test_xp_by_test[tid] = sc

    for cts in completed_test_rows:
        if getattr(cts, "xp_awarded", False):
            amt = float(getattr(cts, "xp_awarded_amount", 10) or 10)
            awarded_test_xp_by_test[cts.coding_test_id] = max(
                awarded_test_xp_by_test.get(cts.coding_test_id, 0.0),
                amt,
            )

    test_xp = sum(awarded_test_xp_by_test.values())
    gross_xp = int(round(practice_xp + test_xp))
    xp_deducted = get_student_xp_penalty_total(db, stu_id)
    total_xp = max(0, gross_xp - xp_deducted)
    tests_done = len({cts.coding_test_id for cts in completed_test_rows})

    return {
        "xp": total_xp,
        "gross_xp": gross_xp,
        "xp_deducted": xp_deducted,
        "tests_completed": tests_done,
        "problems_solved": len(solved_problems),
    }


def _batch_student_progress(
    students: List[User],
    db: Session,
    *,
    course_id: Optional[int] = None,
) -> List[StudentProgress]:
    """
    Eliminates N+1 queries across /teacher/students, /teacher/overview, and /student/overview.
    Computes XP, roll number, course context, submission counts, accepted counts, distinct attempted
    problems, assignment counts, and last_active for N students in ~6 batched SQL queries total.
    """
    if not students:
        return []
    sids = [s.id for s in students]
    xp_map = _compute_batch_xp(db, sids)
    roll_map = get_student_roll_map(db, sids, course_id=course_id)

    sub_agg = (
        db.query(
            Submission.user_id,
            func.count(Submission.id),
            func.count(func.distinct(Submission.problem_id)),
            func.max(Submission.submitted_at),
        )
        .filter(Submission.user_id.in_(sids))
        .group_by(Submission.user_id)
        .all()
    )
    sub_stats = {int(uid): (int(cnt), int(att), last_at) for uid, cnt, att, last_at in sub_agg}

    acc_agg = (
        db.query(Submission.user_id, func.count(Submission.id))
        .filter(Submission.user_id.in_(sids), Submission.status == STATUS_ACCEPTED)
        .group_by(Submission.user_id)
        .all()
    )
    acc_map = {int(uid): int(cnt) for uid, cnt in acc_agg}

    asgn_agg = (
        db.query(AssignmentStudent.student_id, func.count(AssignmentStudent.id))
        .filter(AssignmentStudent.student_id.in_(sids))
        .group_by(AssignmentStudent.student_id)
        .all()
    )
    asgn_map = {int(uid): int(cnt) for uid, cnt in asgn_agg}

    out: List[StudentProgress] = []
    for stu in students:
        st = xp_map.get(stu.id, {"xp": 0, "tests_completed": 0, "problems_solved": 0})
        rm = roll_map.get(stu.id, {})
        total_subs, attempted, last_at = sub_stats.get(stu.id, (0, 0, None))
        is_act = stu.is_active is not False
        acc_status = "deactivated" if not is_act else ("active" if stu.password_hash else "invited")
        out.append(
            StudentProgress(
                user_id=stu.id,
                name=stu.name,
                email=stu.email,
                roll_number=rm.get("roll_number"),
                course_id=rm.get("course_id"),
                course_name=rm.get("course_name"),
                academic_year=rm.get("academic_year"),
                department=rm.get("department"),
                division=rm.get("division"),
                account_status=acc_status,
                is_active=is_act,
                enrollments=rm.get("enrollments", []),
                joined_at=stu.created_at,
                xp=st["xp"],
                tests_completed=st["tests_completed"],
                problems_solved=st["problems_solved"],
                total_submissions=total_subs,
                accepted_submissions=acc_map.get(stu.id, 0),
                problems_attempted=attempted,
                assignments_assigned=asgn_map.get(stu.id, 0),
                last_active=last_at,
            )
        )
    return out


def _student_progress(stu: User, db: Session) -> StudentProgress:
    return _batch_student_progress([stu], db)[0]


@router.get("/leaderboard", response_model=List[LeaderboardEntry], tags=["Leaderboard"])
def get_leaderboard(
    course_id: Optional[int] = Query(None),
    period: str = Query("overall", pattern="^(overall|weekly|monthly)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Authenticated users. Student emails are only shown to teachers/admins.
    - Without course_id: preserves the department-wide global leaderboard.
    - With course_id: verifies course membership/teacher authorization and computes
      strictly course-scoped XP (never mixing XP from other courses).
    """
    show_email = current_user.role in ("teacher", "admin")
    if course_id is not None:
        require_course_member(db, course_id, current_user)
        entries = compute_course_xp_and_leaderboard(db, course_id, period=period, show_email=show_email)
        return [
            LeaderboardEntry(
                rank=e["rank"],
                user_id=e["user_id"],
                name=e["name"],
                email=e["email"],
                role=e["role"],
                tests_completed=e["tests_completed"],
                problems_solved=e["problems_solved"],
                xp=e["xp"],
            )
            for e in entries
        ]

    students = db.query(User).filter(User.role == "student").all()
    xp_map = _compute_batch_xp(db, [s.id for s in students])
    results = []

    for stu in students:
        stats = xp_map.get(stu.id, {"xp": 0, "tests_completed": 0, "problems_solved": 0})
        results.append(
            {
                "user_id": stu.id,
                "name": stu.name,
                "email": stu.email if show_email else None,
                "role": stu.role,
                "tests_completed": stats["tests_completed"],
                "problems_solved": stats["problems_solved"],
                "xp": stats["xp"],
            }
        )

    results.sort(key=lambda x: (x["xp"], x["problems_solved"], x["tests_completed"]), reverse=True)

    return [
        LeaderboardEntry(
            rank=idx,
            user_id=entry["user_id"],
            name=entry["name"],
            email=entry["email"],
            role=entry["role"],
            tests_completed=entry["tests_completed"],
            problems_solved=entry["problems_solved"],
            xp=entry["xp"],
        )
        for idx, entry in enumerate(results, start=1)
    ]


@router.get("/teacher/overview", response_model=TeacherOverview, tags=["Teacher Dashboard"])
def teacher_overview(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    import main as main_mod

    students = db.query(User).filter(User.role == "student").all()
    total_students = len(students)
    total_tests = db.query(CodingTest).filter(CodingTest.archived_at.is_(None)).count()

    completed_pairs = (
        db.query(CodingTestStudent)
        .filter(CodingTestStudent.status.in_(COMPLETED_TEST_STATUSES))
        .count()
    )
    possible_pairs = total_students * total_tests
    completion_rate = round((completed_pairs / possible_pairs) * 100, 1) if possible_pairs else 0.0

    difficulty_breakdown = {
        level: db.query(Problem).filter(Problem.difficulty == level, Problem.archived_at.is_(None)).count()
        for level in ("Easy", "Medium", "Hard")
    }

    week_ago = datetime.utcnow() - timedelta(days=7)
    recent = db.query(Submission).order_by(desc(Submission.submitted_at), desc(Submission.id)).limit(8).all()

    progress = _batch_student_progress(students, db)
    progress.sort(key=lambda p: (p.xp, p.problems_solved, p.total_submissions), reverse=True)

    return TeacherOverview(
        total_students=total_students,
        total_teachers=db.query(User).filter(User.role.in_(["teacher", "admin"])).count(),
        total_problems=db.query(Problem).filter(Problem.archived_at.is_(None)).count(),
        my_problems=db.query(Problem).filter(Problem.created_by == current_user.id, Problem.archived_at.is_(None)).count(),
        total_assignments=db.query(Assignment).filter(Assignment.archived_at.is_(None)).count(),
        my_assignments=db.query(Assignment).filter(Assignment.created_by == current_user.id, Assignment.archived_at.is_(None)).count(),
        total_coding_tests=total_tests,
        my_coding_tests=db.query(CodingTest).filter(CodingTest.created_by == current_user.id, CodingTest.archived_at.is_(None)).count(),
        total_submissions=db.query(Submission).count(),
        submissions_last_7_days=db.query(Submission).filter(Submission.submitted_at >= week_ago).count(),
        test_completion_rate=completion_rate,
        difficulty_breakdown=difficulty_breakdown,
        recent_submissions=[main_mod._submission_to_response(s, db, include_details=False, is_teacher=True) for s in recent],
        top_students=progress[:5],
    )


@router.get("/teacher/students", response_model=List[StudentProgress], tags=["Teacher Dashboard"])
def teacher_student_roster(
    course_id: Optional[int] = Query(None),
    academic_year: Optional[str] = Query(None),
    division: Optional[str] = Query(None),
    roll_number: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    include_inactive: bool = Query(True),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    allowed_sids = get_teacher_scoped_student_ids(db, current_user, course_id=course_id)
    q = db.query(User).filter(User.role == "student")
    if not include_inactive:
        q = q.filter(User.is_active.is_(True))
    if allowed_sids is not None:
        if not allowed_sids:
            return []
        q = q.filter(User.id.in_(allowed_sids))
    students = q.order_by(User.name).all()
    rows = _batch_student_progress(students, db, course_id=course_id)

    if academic_year and academic_year.strip():
        ay = academic_year.strip().lower()
        rows = [r for r in rows if ay in (r.academic_year or "").lower()]
    if division and division.strip():
        dv = division.strip().lower()
        rows = [r for r in rows if dv in (r.division or "").lower()]
    if roll_number and roll_number.strip():
        rn = roll_number.strip().lower()
        rows = [r for r in rows if r.roll_number and rn in r.roll_number.lower()]
    if search and search.strip():
        sq = search.strip().lower()
        sq_num = sq.replace("stu-", "").lstrip("0") if sq.startswith("stu-") else sq
        rows = [
            r for r in rows
            if sq in r.name.lower()
            or sq in r.email.lower()
            or (r.roll_number and sq in r.roll_number.lower())
            or sq == str(r.user_id)
            or (sq_num and sq_num == str(r.user_id))
            or sq in f"stu-{r.user_id:04d}"
        ]
    rows.sort(key=lambda r: (roll_number_sort_key(r.roll_number), r.name.lower()))
    return rows


@router.get("/student/overview", response_model=StudentOverview, tags=["Student Dashboard"])
def student_overview(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("student")),
):
    import main as main_mod

    sync_all_overdue_penalties(db, student_id=current_user.id)
    db.commit()

    all_students = db.query(User).filter(User.role == "student").all()
    ranking = _batch_student_progress(all_students, db)
    ranking.sort(key=lambda p: (p.xp, p.problems_solved, p.tests_completed), reverse=True)
    rank = next((idx for idx, p in enumerate(ranking, start=1) if p.user_id == current_user.id), None)
    me = next((p for p in ranking if p.user_id == current_user.id), None) or _student_progress(current_user, db)

    my_assignments = (
        db.query(Assignment)
        .join(AssignmentStudent)
        .filter(AssignmentStudent.student_id == current_user.id, Assignment.archived_at.is_(None))
        .all()
    )
    now = datetime.utcnow()
    sorted_assignments = sorted(
        my_assignments,
        key=lambda a: (
            0 if (a.deadline is not None and a.deadline >= now) else (1 if a.deadline is None else 2),
            a.deadline or now,
        ),
    )[:8]

    tests = db.query(CodingTest).filter(CodingTest.archived_at.is_(None)).order_by(desc(CodingTest.created_at)).all()
    test_responses = [main_mod._build_coding_test_response(t, current_user.id, db=db) for t in tests]
    pending_tests = [t for t in test_responses if t.my_status not in COMPLETED_TEST_STATUSES][:5]

    recent = (
        db.query(Submission)
        .filter(Submission.user_id == current_user.id)
        .order_by(desc(Submission.submitted_at), desc(Submission.id))
        .limit(5)
        .all()
    )

    return StudentOverview(
        xp=me.xp,
        rank=rank,
        total_ranked=len(ranking),
        roll_number=me.roll_number,
        course_name=me.course_name,
        academic_year=me.academic_year,
        division=me.division,
        enrollments=me.enrollments,
        tests_completed=me.tests_completed,
        tests_available=len(tests),
        problems_solved=me.problems_solved,
        total_submissions=me.total_submissions,
        accepted_submissions=me.accepted_submissions,
        problems_attempted=me.problems_attempted,
        total_problems=db.query(Problem).filter(Problem.archived_at.is_(None)).count(),
        assignments_assigned=len(my_assignments),
        upcoming_deadlines=[main_mod._build_assignment_response(a, db=db, student_id=current_user.id) for a in sorted_assignments],
        pending_tests=pending_tests,
        recent_submissions=[main_mod._submission_to_response(s, db, include_details=False, is_teacher=False) for s in recent],
    )



# =========================================================
# PHASE 2: STUDENT PERFORMANCE ANALYTICS
# =========================================================

@router.get("/student/analytics/summary", tags=["Student Analytics"])
def get_student_analytics_summary(
    period: str = Query("monthly", pattern="^(weekly|monthly|custom)$"),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("student")),
):
    """Authenticated student's own weekly/monthly/custom performance analytics."""
    return build_student_analytics(
        db,
        current_user,
        period=period,
        start_date=start_date,
        end_date=end_date,
        include_activity_records=True,
    )


# =========================================================
# PHASE 3: TEACHER & CLASS PERFORMANCE ANALYTICS
# =========================================================

@router.get("/teacher/analytics/class", tags=["Teacher Analytics"])
def get_teacher_class_analytics(
    period: str = Query("monthly", pattern="^(weekly|monthly|custom)$"),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    course_id: Optional[int] = Query(None),
    academic_year: Optional[str] = Query(None),
    division: Optional[str] = Query(None),
    roll_number: Optional[str] = Query(None),
    activity_type: Optional[str] = Query(None, pattern="^(coding_test|assignment|practical)$"),
    student_id: Optional[int] = Query(None),
    assignment_id: Optional[int] = Query(None),
    practical_id: Optional[int] = Query(None),
    coding_test_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    """Overall class (or course-scoped) performance analytics with strict course authorization."""
    allowed_sids = get_teacher_scoped_student_ids(db, current_user, course_id=course_id)
    if student_id is not None and allowed_sids is not None and student_id not in set(allowed_sids):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to access this student's analytics.")
    return build_class_analytics(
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
        allowed_student_ids=allowed_sids,
    )


@router.get("/teacher/analytics/student/{student_id}", tags=["Teacher Analytics"])
def get_teacher_student_analytics(
    student_id: int,
    period: str = Query("monthly", pattern="^(weekly|monthly|custom)$"),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    course_id: Optional[int] = Query(None),
    activity_type: Optional[str] = Query(None, pattern="^(coding_test|assignment|practical)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    """Detailed individual student performance analytics for teachers/admins (optionally course-scoped)."""
    allowed_sids = get_teacher_scoped_student_ids(db, current_user, course_id=course_id)
    if allowed_sids is not None and student_id not in set(allowed_sids):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to access this student's analytics.")
    student = db.query(User).filter(User.id == student_id, User.role == "student").first()
    if not student:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student not found.")
    return build_student_analytics(
        db,
        student,
        period=period,
        start_date=start_date,
        end_date=end_date,
        include_activity_records=True,
        course_id=course_id,
        activity_type=activity_type,
    )
