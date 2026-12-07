"""Phase 12 modular router: Leaderboard & Role-Based Dashboard Analytics."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import List

from fastapi import APIRouter, Depends
from sqlalchemy import desc, func
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_roles, require_teacher
from app.database import get_db
from app.grading.worker import STATUS_ACCEPTED, TERMINAL_STATUSES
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
    total_xp = int(round(practice_xp + test_xp))
    tests_done = len({cts.coding_test_id for cts in completed_test_rows})

    return {
        "xp": total_xp,
        "tests_completed": tests_done,
        "problems_solved": len(solved_problems),
    }


def _student_progress(stu: User, db: Session) -> StudentProgress:
    stats = compute_student_xp_and_stats(stu.id, db)
    subs_q = db.query(Submission).filter(Submission.user_id == stu.id)
    total_subs = subs_q.count()
    accepted = subs_q.filter(Submission.status == STATUS_ACCEPTED).count()
    attempted = (
        db.query(func.count(func.distinct(Submission.problem_id)))
        .filter(Submission.user_id == stu.id)
        .scalar()
        or 0
    )
    last_sub = subs_q.order_by(desc(Submission.submitted_at)).first()
    assigned = db.query(AssignmentStudent).filter(AssignmentStudent.student_id == stu.id).count()

    return StudentProgress(
        user_id=stu.id,
        name=stu.name,
        email=stu.email,
        joined_at=stu.created_at,
        xp=stats["xp"],
        tests_completed=stats["tests_completed"],
        problems_solved=stats["problems_solved"],
        total_submissions=total_subs,
        accepted_submissions=accepted,
        problems_attempted=attempted,
        assignments_assigned=assigned,
        last_active=last_sub.submitted_at if last_sub else None,
    )


@router.get("/leaderboard", response_model=List[LeaderboardEntry], tags=["Leaderboard"])
def get_leaderboard(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Authenticated users. Student emails are only shown to teachers/admins."""
    show_email = current_user.role in ("teacher", "admin")
    students = db.query(User).filter(User.role == "student").all()
    results = []

    for stu in students:
        stats = compute_student_xp_and_stats(stu.id, db)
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

    progress = [_student_progress(s, db) for s in students]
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
    db: Session = Depends(get_db),
    _teacher: User = Depends(require_teacher),
):
    students = db.query(User).filter(User.role == "student").order_by(User.name).all()
    return [_student_progress(s, db) for s in students]


@router.get("/student/overview", response_model=StudentOverview, tags=["Student Dashboard"])
def student_overview(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("student")),
):
    import main as main_mod

    me = _student_progress(current_user, db)

    ranking = [_student_progress(s, db) for s in db.query(User).filter(User.role == "student").all()]
    ranking.sort(key=lambda p: (p.xp, p.problems_solved, p.tests_completed), reverse=True)
    rank = next((idx for idx, p in enumerate(ranking, start=1) if p.user_id == current_user.id), None)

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
    test_responses = [main_mod._build_coding_test_response(t, current_user.id) for t in tests]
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
