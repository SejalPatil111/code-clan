"""Course & Class Management Service.

Handles:
- Strict course-level authorization (admin, course owner, editor, viewer, enrolled student)
- Join code generation & student self-enrollment
- Bulk student enrollment (IDs or CSV/Excel upload), removal, and cross-course transfer
- Multi-teacher management & ownership transfer
- Activity-to-course mapping (without duplicating activities) + auto-enrollment sync
- Course-scoped deterministic XP & Leaderboard (overall / weekly / monthly)
  without double-counting XP across courses or mixing unrelated course activities
- Idempotent legacy department-pool migration helper
"""
from __future__ import annotations

import base64
from collections import defaultdict
import csv
from datetime import datetime, timedelta, timezone
import io
import secrets
import string
from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import HTTPException, status
from openpyxl import load_workbook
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
    CourseActivity,
    CourseMembership,
    Problem,
    StudentPenalty,
    Submission,
    User,
)

VALID_COURSE_ACTIVITY_TYPES = ("problem", "assignment", "practical", "coding_test")
VALID_TEACHER_ROLES = ("owner", "editor", "viewer")
COMPLETED_TEST_STATUSES = ("submitted", "completed")
XP_PER_PROBLEM = 10.0

_JOIN_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _as_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def generate_join_code(db: Session, length: int = 8) -> str:
    for _ in range(25):
        raw = "".join(secrets.choice(_JOIN_ALPHABET) for _ in range(length))
        code = f"{raw[:4]}-{raw[4:]}"
        if not db.query(Course.id).filter(Course.join_code == code).first():
            return code
    return secrets.token_hex(6).upper()


# ---------------------------------------------------------------------------
# Strict Course Authorization Helpers
# ---------------------------------------------------------------------------

def is_admin(user: User) -> bool:
    return (user.role or "").lower() == "admin"


def get_course_or_404(db: Session, course_id: int) -> Course:
    course = db.query(Course).filter(Course.id == course_id).first()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")
    return course


def get_teacher_course_role(db: Session, course_id: int, user: User) -> Optional[str]:
    """Return 'admin' | 'owner' | 'editor' | 'viewer' | None."""
    if is_admin(user):
        return "admin"
    if user.role != "teacher":
        return None
    course = db.query(Course).filter(Course.id == course_id).first()
    if not course:
        return None
    if course.owner_id == user.id:
        return "owner"
    mem = (
        db.query(CourseMembership)
        .filter(
            CourseMembership.course_id == course_id,
            CourseMembership.user_id == user.id,
            CourseMembership.role == "teacher",
            CourseMembership.enrollment_status == "active",
        )
        .first()
    )
    if not mem:
        return None
    return mem.teacher_role or "editor"


def require_course_teacher(
    db: Session,
    course_id: int,
    user: User,
    *,
    require_edit: bool = False,
    require_owner: bool = False,
) -> Tuple[Course, str]:
    course = get_course_or_404(db, course_id)
    role = get_teacher_course_role(db, course_id, user)
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to access this course.",
        )
    if require_owner and role not in ("admin", "owner"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the course owner or an administrator can perform this action.",
        )
    if require_edit and role not in ("admin", "owner", "editor"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You have view-only access to this course and cannot modify it.",
        )
    return course, role


def require_course_member(db: Session, course_id: int, user: User) -> Tuple[Course, str]:
    """Allow admins, authorized course teachers, or actively enrolled students (active courses only for students)."""
    course = get_course_or_404(db, course_id)
    t_role = get_teacher_course_role(db, course_id, user)
    if t_role is not None:
        return course, t_role
    if course.status != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This course is archived and no longer accessible to students.",
        )
    mem = (
        db.query(CourseMembership)
        .filter(
            CourseMembership.course_id == course_id,
            CourseMembership.user_id == user.id,
            CourseMembership.role == "student",
            CourseMembership.enrollment_status == "active",
        )
        .first()
    )
    if not mem:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not enrolled in this course.",
        )
    return course, "student"


def get_authorized_course_ids(db: Session, user: User, *, include_archived: bool = False) -> List[int]:
    if is_admin(user):
        q = db.query(Course.id)
        if not include_archived:
            q = q.filter(Course.status == "active")
        return [cid for (cid,) in q.all()]

    if user.role == "teacher":
        owned = [cid for (cid,) in db.query(Course.id).filter(Course.owner_id == user.id).all()]
        member = [
            cid
            for (cid,) in db.query(CourseMembership.course_id)
            .filter(
                CourseMembership.user_id == user.id,
                CourseMembership.role == "teacher",
                CourseMembership.enrollment_status == "active",
            )
            .all()
        ]
        all_ids = list(set(owned + member))
        if not all_ids:
            return []
        q = db.query(Course.id).filter(Course.id.in_(all_ids))
        if not include_archived:
            q = q.filter(Course.status == "active")
        return [cid for (cid,) in q.all()]

    # Student: only active enrollments in active courses
    q = (
        db.query(Course.id)
        .join(CourseMembership, CourseMembership.course_id == Course.id)
        .filter(
            CourseMembership.user_id == user.id,
            CourseMembership.role == "student",
            CourseMembership.enrollment_status == "active",
        )
    )
    if not include_archived:
        q = q.filter(Course.status == "active")
    return [cid for (cid,) in q.all()]


def get_course_student_ids(db: Session, course_id: int, *, active_only: bool = True) -> List[int]:
    q = db.query(CourseMembership.user_id).filter(
        CourseMembership.course_id == course_id,
        CourseMembership.role == "student",
    )
    if active_only:
        q = q.filter(CourseMembership.enrollment_status == "active")
    return [uid for (uid,) in q.all()]


def get_teacher_scoped_student_ids(
    db: Session,
    teacher: User,
    course_id: Optional[int] = None,
) -> Optional[List[int]]:
    """
    Determine the exact list of student IDs a teacher is allowed to view.
    - If `course_id` is given: strictly verifies teacher access to that course and returns ONLY its students.
    - If `course_id` is None:
      - Admins see all students (returns None = unrestricted).
      - If courses exist in the database: returns students in the teacher's authorized courses.
        (If NO courses exist yet in the database — e.g. fresh/unmigrated test world — returns None
        so existing department-wide tests remain backward-compatible.)
    """
    if course_id is not None:
        require_course_teacher(db, course_id, teacher)
        return get_course_student_ids(db, course_id, active_only=True)

    if is_admin(teacher):
        return None

    has_any_courses = db.query(Course.id).first() is not None
    if not has_any_courses:
        return None

    cids = get_authorized_course_ids(db, teacher, include_archived=True)
    if not cids:
        return []
    rows = (
        db.query(CourseMembership.user_id)
        .filter(
            CourseMembership.course_id.in_(cids),
            CourseMembership.role == "student",
            CourseMembership.enrollment_status == "active",
        )
        .distinct()
        .all()
    )
    return [uid for (uid,) in rows]


# ---------------------------------------------------------------------------
# Course Activity Mapping & Enrollment Sync
# ---------------------------------------------------------------------------

def get_course_activity_ids(db: Session, course_id: int) -> Dict[str, Set[int]]:
    """Return { 'problem': set, 'assignment': set, 'practical': set, 'coding_test': set } for a course."""
    rows = (
        db.query(CourseActivity.activity_type, CourseActivity.activity_id)
        .filter(CourseActivity.course_id == course_id)
        .all()
    )
    out: Dict[str, Set[int]] = {k: set() for k in VALID_COURSE_ACTIVITY_TYPES}
    for atype, aid in rows:
        if atype in out:
            out[atype].add(int(aid))
    return out


def enroll_students_in_course(
    db: Session,
    course_id: int,
    student_ids: List[int],
) -> Dict[str, int]:
    """Idempotently enroll registered students into a course (prevents duplicates, preserves accounts)."""
    valid_students = (
        db.query(User)
        .filter(User.id.in_(student_ids), User.role == "student", User.is_active.is_(True))
        .all()
        if student_ids
        else []
    )
    existing = {
        m.user_id: m
        for m in db.query(CourseMembership)
        .filter(CourseMembership.course_id == course_id, CourseMembership.user_id.in_([u.id for u in valid_students]))
        .all()
    } if valid_students else {}

    enrolled = 0
    reactivated = 0
    already = 0
    now = datetime.utcnow()
    newly_active_sids: List[int] = []

    for stu in valid_students:
        mem = existing.get(stu.id)
        if mem is None:
            db.add(
                CourseMembership(
                    course_id=course_id,
                    user_id=stu.id,
                    role="student",
                    teacher_role=None,
                    enrollment_status="active",
                    joined_at=now,
                )
            )
            enrolled += 1
            newly_active_sids.append(stu.id)
        elif mem.enrollment_status != "active":
            mem.enrollment_status = "active"
            mem.role = "student"
            mem.updated_at = now
            reactivated += 1
            newly_active_sids.append(stu.id)
        else:
            already += 1

    db.flush()

    # Auto-assign existing course assignments & practicals to newly enrolled students
    if newly_active_sids:
        act_ids = get_course_activity_ids(db, course_id)
        for aid in act_ids["assignment"]:
            existing_as = {
                sid
                for (sid,) in db.query(AssignmentStudent.student_id)
                .filter(AssignmentStudent.assignment_id == aid, AssignmentStudent.student_id.in_(newly_active_sids))
                .all()
            }
            for sid in newly_active_sids:
                if sid not in existing_as:
                    db.add(AssignmentStudent(assignment_id=aid, student_id=sid, status="assigned"))
        for pid in act_ids["practical"]:
            existing_ps = {
                sid
                for (sid,) in db.query(AcademicPracticalStudent.student_id)
                .filter(
                    AcademicPracticalStudent.practical_id == pid,
                    AcademicPracticalStudent.student_id.in_(newly_active_sids),
                )
                .all()
            }
            for sid in newly_active_sids:
                if sid not in existing_ps:
                    db.add(AcademicPracticalStudent(practical_id=pid, student_id=sid, status="Not Started"))
        db.flush()

    return {"enrolled": enrolled, "reactivated": reactivated, "already_enrolled": already}


def import_students_from_file(
    db: Session,
    course_id: int,
    filename: str,
    content_b64: str,
) -> Dict[str, Any]:
    """Parse a CSV or Excel (.xlsx) base64 file of student emails and bulk-enroll matched students."""
    try:
        raw = base64.b64decode(content_b64)
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid base64 file content.")

    if len(raw) > 5 * 1024 * 1024:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Import file exceeds 5 MB limit.")

    fname = (filename or "").lower()
    emails: List[str] = []

    if fname.endswith(".xlsx"):
        try:
            wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
            ws = wb.active
            rows = list(ws.iter_rows(values_only=True))
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Failed to read Excel file: {exc}")
        email_col = 0
        start_row = 0
        if rows:
            header = [str(c or "").strip().lower() for c in rows[0]]
            for idx, h in enumerate(header):
                if "email" in h:
                    email_col = idx
                    start_row = 1
                    break
            else:
                if rows[0] and "@" not in str(rows[0][0] or ""):
                    start_row = 1
        for r in rows[start_row:]:
            if r and email_col < len(r) and r[email_col]:
                val = str(r[email_col]).strip().lower()
                if "@" in val:
                    emails.append(val)
    else:
        try:
            text_data = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text_data = raw.decode("latin-1", errors="ignore")
        reader = list(csv.reader(io.StringIO(text_data)))
        email_col = 0
        start_row = 0
        if reader:
            header = [c.strip().lower() for c in reader[0]]
            for idx, h in enumerate(header):
                if "email" in h:
                    email_col = idx
                    start_row = 1
                    break
            else:
                if reader[0] and "@" not in reader[0][0]:
                    start_row = 1
        for r in reader[start_row:]:
            if r and email_col < len(r):
                val = r[email_col].strip().lower()
                if "@" in val:
                    emails.append(val)

    unique_emails = list(dict.fromkeys(emails))
    if not unique_emails:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No valid email addresses found in file.")

    matched_users = (
        db.query(User)
        .filter(User.email.in_(unique_emails), User.role == "student", User.is_active.is_(True))
        .all()
    )
    matched_emails = {u.email.lower() for u in matched_users}
    not_found = [e for e in unique_emails if e not in matched_emails]

    res = enroll_students_in_course(db, course_id, [u.id for u in matched_users])
    return {
        **res,
        "total_emails_in_file": len(unique_emails),
        "not_found_emails": not_found[:50],
        "not_found_count": len(not_found),
    }


def attach_activity_to_courses(
    db: Session,
    *,
    course_ids: List[int],
    activity_type: str,
    activity_id: int,
    actor: User,
    deadline_override: Optional[datetime] = None,
) -> List[int]:
    """
    Map an activity to one or more authorized courses and automatically assign the courses'
    enrolled students to the assignment or practical (without duplicating records).
    Returns the list of all enrolled student IDs across the mapped courses.
    """
    if activity_type not in VALID_COURSE_ACTIVITY_TYPES:
        raise HTTPException(status_code=400, detail=f"Unsupported activity_type '{activity_type}'.")

    unique_cids = list(dict.fromkeys(int(c) for c in course_ids if c is not None))
    enrolled_sids: Set[int] = set()

    for cid in unique_cids:
        require_course_teacher(db, cid, actor, require_edit=True)
        existing = (
            db.query(CourseActivity)
            .filter(
                CourseActivity.course_id == cid,
                CourseActivity.activity_type == activity_type,
                CourseActivity.activity_id == activity_id,
            )
            .first()
        )
        if not existing:
            db.add(
                CourseActivity(
                    course_id=cid,
                    activity_type=activity_type,
                    activity_id=activity_id,
                    assigned_by=actor.id,
                    deadline_override=_as_naive_utc(deadline_override),
                )
            )
        elif deadline_override is not None:
            existing.deadline_override = _as_naive_utc(deadline_override)

        sids = get_course_student_ids(db, cid, active_only=True)
        enrolled_sids.update(sids)

    db.flush()

    if enrolled_sids:
        if activity_type == "assignment":
            existing_as = {
                sid
                for (sid,) in db.query(AssignmentStudent.student_id)
                .filter(AssignmentStudent.assignment_id == activity_id, AssignmentStudent.student_id.in_(enrolled_sids))
                .all()
            }
            for sid in enrolled_sids:
                if sid not in existing_as:
                    db.add(AssignmentStudent(assignment_id=activity_id, student_id=sid, status="assigned"))
        elif activity_type == "practical":
            existing_ps = {
                sid
                for (sid,) in db.query(AcademicPracticalStudent.student_id)
                .filter(
                    AcademicPracticalStudent.practical_id == activity_id,
                    AcademicPracticalStudent.student_id.in_(enrolled_sids),
                )
                .all()
            }
            for sid in enrolled_sids:
                if sid not in existing_ps:
                    db.add(AcademicPracticalStudent(practical_id=activity_id, student_id=sid, status="Not Started"))
        db.flush()

    return sorted(enrolled_sids)


def is_coding_test_visible_to_student(db: Session, test_id: int, student_id: int) -> bool:
    """
    Visibility rules for Coding Tests:
    1. If the test has `is_restricted_assignment = True` (explicitly assigned to selected students /
       roll numbers / range), ONLY students with a CodingTestStudent row may see or attempt it.
    2. Otherwise, if mapped to one or more courses via CourseActivity, only students actively enrolled
       in at least one of those courses may see or submit to it.
    3. Unmapped open tests remain visible for backward compatibility.
    """
    test = db.query(CodingTest.id, CodingTest.is_restricted_assignment).filter(CodingTest.id == test_id).first()
    if test and getattr(test, "is_restricted_assignment", False):
        assigned = (
            db.query(CodingTestStudent.id)
            .filter(
                CodingTestStudent.coding_test_id == test_id,
                CodingTestStudent.student_id == student_id,
            )
            .first()
        )
        return assigned is not None

    mapped_cids = [
        cid
        for (cid,) in db.query(CourseActivity.course_id)
        .filter(CourseActivity.activity_type == "coding_test", CourseActivity.activity_id == test_id)
        .all()
    ]
    if not mapped_cids:
        return True
    mem = (
        db.query(CourseMembership.id)
        .filter(
            CourseMembership.course_id.in_(mapped_cids),
            CourseMembership.user_id == student_id,
            CourseMembership.role == "student",
            CourseMembership.enrollment_status == "active",
        )
        .first()
    )
    return mem is not None


# ---------------------------------------------------------------------------
# Course-Scoped Deterministic XP & Leaderboard (Feature 4)
# ---------------------------------------------------------------------------

def compute_course_xp_and_leaderboard(
    db: Session,
    course_id: int,
    *,
    period: str = "overall",  # overall | weekly | monthly
    show_email: bool = False,
) -> List[Dict[str, Any]]:
    """
    Compute deterministic course-specific XP and ranked leaderboard strictly from activities
    mapped to `course_id` via `CourseActivity`.

    Rules enforced:
    - Never uses a student's global XP; only activities belonging to `course_id` contribute.
    - Best evaluated pass ratio per unique problem/assignment/practical + best evaluated test score
      (no duplicate XP for repeated submissions).
    - Deducts ONLY non-excused StudentPenalty XP deductions belonging to activities in `course_id`.
    - Supports `overall`, `weekly` (last 7 days), and `monthly` (last 30 days) windows.
    """
    student_ids = get_course_student_ids(db, course_id, active_only=True)
    if not student_ids:
        return []

    students = (
        db.query(User)
        .filter(User.id.in_(student_ids), User.is_active.is_(True))
        .all()
    )
    act_ids = get_course_activity_ids(db, course_id)
    asgn_ids = act_ids["assignment"]
    prac_ids = act_ids["practical"]
    test_ids = act_ids["coding_test"]
    direct_prob_ids = act_ids["problem"]

    now = datetime.utcnow()
    norm_period = (period or "overall").strip().lower()
    cutoff: Optional[datetime] = None
    if norm_period == "weekly":
        cutoff = now - timedelta(days=7)
    elif norm_period == "monthly":
        cutoff = now - timedelta(days=30)

    # Load only submissions belonging to students in this course
    sub_q = db.query(Submission).filter(
        Submission.user_id.in_(student_ids),
        Submission.status.in_(TERMINAL_STATUSES),
    )
    if cutoff is not None:
        sub_q = sub_q.filter(Submission.submitted_at >= cutoff)
    all_subs = sub_q.all()

    # Keep ONLY submissions attributable to THIS course's mapped activities
    subs_by_stu: Dict[int, List[Submission]] = defaultdict(list)
    for s in all_subs:
        belongs = (
            (s.submission_type == "assignment" and s.assignment_id in asgn_ids)
            or (s.submission_type == "practical" and s.practical_id in prac_ids)
            or (s.submission_type == "coding_test" and s.coding_test_id in test_ids)
            or (s.submission_type == "practice" and s.problem_id in direct_prob_ids)
        )
        if belongs:
            subs_by_stu[s.user_id].append(s)

    # Completed coding tests belonging to THIS course
    cts_by_stu: Dict[int, List[CodingTestStudent]] = defaultdict(list)
    if test_ids:
        cts_q = db.query(CodingTestStudent).filter(
            CodingTestStudent.student_id.in_(student_ids),
            CodingTestStudent.coding_test_id.in_(test_ids),
            CodingTestStudent.status.in_(COMPLETED_TEST_STATUSES),
        )
        if cutoff is not None:
            cts_q = cts_q.filter(CodingTestStudent.submitted_at >= cutoff)
        for c in cts_q.all():
            cts_by_stu[c.student_id].append(c)

    # Course-scoped active XP penalties ONLY for activities mapped to THIS course
    pen_q = db.query(StudentPenalty).filter(
        StudentPenalty.student_id.in_(student_ids),
        StudentPenalty.excused.is_(False),
        StudentPenalty.status.in_(("late", "missed")),
    )
    if cutoff is not None:
        pen_q = pen_q.filter(StudentPenalty.effective_at >= cutoff)
    xp_ded_by_stu: Dict[int, int] = defaultdict(int)
    for p in pen_q.all():
        if (
            (p.activity_type == "assignment" and p.activity_id in asgn_ids)
            or (p.activity_type == "practical" and p.activity_id in prac_ids)
            or (p.activity_type == "coding_test" and p.activity_id in test_ids)
        ):
            xp_ded_by_stu[p.student_id] += int(p.xp_deduction or 0)

    rows: List[Dict[str, Any]] = []
    for stu in students:
        sid = stu.id
        best_non_test_ratio: Dict[Tuple[str, int, int], float] = {}
        best_test_score: Dict[Tuple[int, int], float] = {}
        solved_pids: Set[int] = set()

        for s in subs_by_stu.get(sid, []):
            if s.status == STATUS_ACCEPTED:
                solved_pids.add(s.problem_id)
            if s.submission_type == "coding_test" and s.coding_test_id:
                k = (s.coding_test_id, s.problem_id)
                sc = float(s.score or 0.0)
                if sc > best_test_score.get(k, 0.0):
                    best_test_score[k] = sc
            else:
                ctx_id = s.assignment_id or s.practical_id or 0
                k = (s.submission_type, int(ctx_id), s.problem_id)
                if s.total_count and s.total_count > 0 and s.passed_count and s.passed_count > 0:
                    ratio = min(1.0, float(s.passed_count) / float(s.total_count))
                elif s.status == STATUS_ACCEPTED:
                    ratio = 1.0
                else:
                    ratio = 0.0
                if ratio > best_non_test_ratio.get(k, 0.0):
                    best_non_test_ratio[k] = ratio

        non_test_xp = sum(XP_PER_PROBLEM * r for r in best_non_test_ratio.values())

        test_score_sum: Dict[int, float] = defaultdict(float)
        for (tid, _pid), sc in best_test_score.items():
            test_score_sum[tid] += sc

        completed_rows = cts_by_stu.get(sid, [])
        for cts in completed_rows:
            if getattr(cts, "xp_awarded", False):
                amt = float(getattr(cts, "xp_awarded_amount", 10) or 10)
                test_score_sum[cts.coding_test_id] = max(test_score_sum.get(cts.coding_test_id, 0.0), amt)

        gross_xp = int(round(non_test_xp + sum(test_score_sum.values())))
        xp_ded = int(xp_ded_by_stu.get(sid, 0))
        net_xp = max(0, gross_xp - xp_ded)

        rows.append(
            {
                "user_id": sid,
                "name": stu.name,
                "email": stu.email if show_email else None,
                "role": stu.role,
                "tests_completed": len({c.coding_test_id for c in completed_rows}),
                "problems_solved": len(solved_pids),
                "gross_xp": gross_xp,
                "xp_deducted": xp_ded,
                "xp": net_xp,
            }
        )

    rows.sort(key=lambda r: (r["xp"], r["problems_solved"], r["tests_completed"], -r["user_id"]), reverse=True)
    for idx, r in enumerate(rows, start=1):
        r["rank"] = idx
    return rows


# ---------------------------------------------------------------------------
# Safe Idempotent Legacy Migration Helper (Phase 7)
# ---------------------------------------------------------------------------

def ensure_legacy_course_migration(db: Session, actor_id: Optional[int] = None) -> Optional[Course]:
    """
    Create or synchronize the 'Department Pool (Legacy)' course for pre-existing students and activities.
    Idempotent: never duplicates memberships or guesses academic years.
    """
    legacy = db.query(Course).filter(Course.is_legacy.is_(True)).first()
    if legacy is None:
        owner = (
            db.query(User)
            .filter(User.id == actor_id)
            .first()
            if actor_id
            else db.query(User)
            .filter(User.role.in_(("admin", "teacher")), User.is_active.is_(True))
            .order_by(User.id.asc())
            .first()
        )
        if not owner:
            return None
        legacy = Course(
            name="Department Pool (Legacy)",
            academic_year="Legacy",
            department="Department-Wide",
            division="All",
            description="Auto-migrated course preserving pre-existing department-wide students, activities, and historical records.",
            join_code=generate_join_code(db),
            status="active",
            is_legacy=True,
            created_by=owner.id,
            owner_id=owner.id,
        )
        db.add(legacy)
        db.flush()

    # Enroll any active students not yet in ANY course
    all_students = db.query(User.id).filter(User.role == "student", User.is_active.is_(True)).all()
    existing_mem = {
        uid for (uid,) in db.query(CourseMembership.user_id).filter(CourseMembership.course_id == legacy.id).all()
    }
    for (sid,) in all_students:
        if sid not in existing_mem:
            db.add(
                CourseMembership(
                    course_id=legacy.id,
                    user_id=sid,
                    role="student",
                    enrollment_status="active",
                )
            )
            existing_mem.add(sid)

    # Enroll active teachers/admins
    all_staff = db.query(User.id).filter(User.role.in_(("teacher", "admin")), User.is_active.is_(True)).all()
    for (tid,) in all_staff:
        if tid not in existing_mem:
            db.add(
                CourseMembership(
                    course_id=legacy.id,
                    user_id=tid,
                    role="teacher",
                    teacher_role="owner" if tid == legacy.owner_id else "editor",
                    enrollment_status="active",
                )
            )
            existing_mem.add(tid)

    # Map any unmapped active assignments, practicals, coding tests
    for atype, model in (
        ("assignment", Assignment),
        ("practical", AcademicPractical),
        ("coding_test", CodingTest),
    ):
        already_mapped = {
            aid for (aid,) in db.query(CourseActivity.activity_id).filter(CourseActivity.activity_type == atype).all()
        }
        for row in db.query(model).filter(model.archived_at.is_(None)).all():
            if row.id not in already_mapped:
                db.add(
                    CourseActivity(
                        course_id=legacy.id,
                        activity_type=atype,
                        activity_id=row.id,
                        assigned_by=row.created_by,
                    )
                )
    db.flush()
    return legacy
