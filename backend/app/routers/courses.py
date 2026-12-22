"""Course & Class Management Router.

Provides strict backend-enforced authorization for:
- Course CRUD, archiving, join-code management
- Multiple teachers per course (owner / editor / viewer) & ownership transfer
- Student enrollment (search, bulk add, CSV/Excel import, join code, remove, transfer)
- Course-wise activity mapping (problems, assignments, practicals, coding tests)
- Course-scoped deterministic leaderboards (overall / weekly / monthly)
- Course-scoped Teacher & Student performance analytics
- Course-scoped Report Exports (XLSX, CSV, PDF, DOCX)
- Admin Legacy Department Pool migration trigger
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.audit import audit
from app.auth import get_current_user, require_admin, require_roles, require_teacher
from app.database import get_db
from app.models import (
    AcademicPractical,
    Assignment,
    CodingTest,
    Course,
    CourseActivity,
    CourseMembership,
    Problem,
    User,
)
from app.rate_limit import client_ip
from app.services.analytics_service import build_class_analytics, build_student_analytics
from app.services.courses import (
    VALID_COURSE_ACTIVITY_TYPES,
    attach_activity_to_courses,
    compute_course_xp_and_leaderboard,
    enroll_students_in_course,
    ensure_legacy_course_migration,
    generate_join_code,
    get_authorized_course_ids,
    get_course_activity_ids,
    get_course_student_ids,
    get_teacher_course_role,
    import_students_from_file,
    is_admin,
    require_course_member,
    require_course_teacher,
)
from app.services.report_data import (
    build_detailed_class_report_data,
    build_detailed_student_report_data,
)
from app.services.report_export import generate_export_file
from app.services.roll_numbers import (
    assign_student_roll_number,
    bulk_assign_roll_numbers,
    resolve_roll_number_selection,
    roll_number_sort_key,
)

router = APIRouter(prefix="/courses", tags=["Course & Class Management"])


# =========================================================
# PYDANTIC SCHEMAS
# =========================================================

class CourseCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=200)
    academic_year: str = Field("Custom", min_length=1, max_length=60)
    department: str = Field("General", min_length=1, max_length=120)
    division: Optional[str] = Field(None, max_length=40)
    semester: Optional[str] = Field(None, max_length=40)
    batch: Optional[str] = Field(None, max_length=60)
    academic_session: Optional[str] = Field(None, max_length=40)
    description: Optional[str] = Field(None, max_length=4000)
    status: str = Field("active", pattern="^(active|archived)$")
    source_course_id: Optional[int] = None
    selection_mode: Optional[str] = Field(None, pattern="^(range|individual|multiple|entire_class)$")
    range_start: Optional[int] = Field(None, ge=1)
    range_end: Optional[int] = Field(None, ge=1)
    roll_numbers_text: Optional[str] = None
    student_ids: Optional[List[int]] = None


class CoursePreviewStudentsRequest(BaseModel):
    source_course_id: int
    mode: str = Field(..., pattern="^(range|individual|multiple|entire_class)$")
    range_start: Optional[int] = Field(None, ge=1)
    range_end: Optional[int] = Field(None, ge=1)
    roll_numbers_text: Optional[str] = None
    student_ids: Optional[List[int]] = None


class CourseUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=200)
    academic_year: Optional[str] = Field(None, min_length=1, max_length=60)
    department: Optional[str] = Field(None, min_length=1, max_length=120)
    division: Optional[str] = Field(None, max_length=40)
    semester: Optional[str] = Field(None, max_length=40)
    batch: Optional[str] = Field(None, max_length=60)
    academic_session: Optional[str] = Field(None, max_length=40)
    description: Optional[str] = Field(None, max_length=4000)
    status: Optional[str] = Field(None, pattern="^(active|archived)$")


class JoinCourseRequest(BaseModel):
    join_code: str = Field(..., min_length=4, max_length=32)


class CourseTeacherAdd(BaseModel):
    user_id: Optional[int] = None
    email: Optional[str] = None
    teacher_role: str = Field("editor", pattern="^(editor|viewer)$")


class CourseTeacherRoleUpdate(BaseModel):
    teacher_role: str = Field(..., pattern="^(editor|viewer)$")


class CourseOwnershipTransfer(BaseModel):
    new_owner_id: int


class CourseStudentsEnrollRequest(BaseModel):
    student_ids: List[int] = Field(..., min_length=1)


class CourseStudentsImportRequest(BaseModel):
    filename: str = Field(..., min_length=1, max_length=200)
    content_b64: str = Field(..., min_length=1, max_length=7_500_000)


class CourseStudentTransferRequest(BaseModel):
    target_course_id: int


class RollNumberUpdateRequest(BaseModel):
    roll_number: Optional[str] = Field(None, max_length=40)


class RollNumberBulkEntry(BaseModel):
    student_id: Optional[int] = None
    email: Optional[str] = None
    roll_number: Optional[str] = Field(None, max_length=40)


class RollNumberBulkAssignRequest(BaseModel):
    entries: List[RollNumberBulkEntry] = Field(..., min_length=1, max_length=2000)


class ResolveSelectionRequest(BaseModel):
    mode: str = Field(..., pattern="^(individual|range|entire_class|multiple)$")
    student_ids: Optional[List[int]] = None
    roll_numbers: Optional[List[str]] = None
    roll_numbers_text: Optional[str] = None
    range_start: Optional[int] = Field(None, ge=1)
    range_end: Optional[int] = Field(None, ge=1)
    activity_type: Optional[str] = Field(None, pattern="^(assignment|practical|coding_test)$")
    activity_id: Optional[int] = None


class CourseActivityAttachRequest(BaseModel):
    activity_type: str = Field(..., pattern="^(problem|assignment|practical|coding_test)$")
    activity_id: int
    deadline_override: Optional[datetime] = None


def _serialize_course(
    db: Session,
    c: Course,
    current_user: User,
    *,
    include_join_code: bool = True,
) -> Dict[str, Any]:
    t_role = get_teacher_course_role(db, c.id, current_user)
    is_staff_viewer = t_role is not None
    student_count = (
        db.query(CourseMembership.id)
        .filter(
            CourseMembership.course_id == c.id,
            CourseMembership.role == "student",
            CourseMembership.enrollment_status == "active",
        )
        .count()
    )
    teacher_count = (
        db.query(CourseMembership.id)
        .filter(
            CourseMembership.course_id == c.id,
            CourseMembership.role == "teacher",
            CourseMembership.enrollment_status == "active",
        )
        .count()
    )
    act_ids = get_course_activity_ids(db, c.id)
    owner_name = c.owner.name if c.owner else f"User #{c.owner_id}"

    return {
        "id": c.id,
        "name": c.name,
        "academic_year": c.academic_year,
        "department": c.department,
        "division": c.division,
        "semester": c.semester,
        "batch": c.batch,
        "academic_session": c.academic_session,
        "description": c.description,
        "join_code": c.join_code if (include_join_code and is_staff_viewer) else None,
        "status": c.status,
        "is_legacy": bool(c.is_legacy),
        "created_by": c.created_by,
        "owner_id": c.owner_id,
        "owner_name": owner_name,
        "my_role": t_role or "student",
        "can_edit": t_role in ("admin", "owner", "editor"),
        "can_manage_teachers": t_role in ("admin", "owner"),
        "student_count": student_count,
        "teacher_count": teacher_count,
        "activity_counts": {k: len(v) for k, v in act_ids.items()},
        "created_at": c.created_at,
        "updated_at": c.updated_at,
    }


# =========================================================
# 1. COURSE CRUD & LISTING
# =========================================================

@router.get("")
def list_courses(
    status_filter: str = Query("active", alias="status", pattern="^(active|archived|all)$"),
    search: Optional[str] = Query(None),
    department: Optional[str] = Query(None),
    academic_year: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    include_archived = status_filter in ("archived", "all") and current_user.role in ("teacher", "admin")
    cids = get_authorized_course_ids(db, current_user, include_archived=include_archived)
    if not cids:
        return []

    q = db.query(Course).filter(Course.id.in_(cids))
    if status_filter == "active":
        q = q.filter(Course.status == "active")
    elif status_filter == "archived":
        q = q.filter(Course.status == "archived")
    if department and department.strip():
        q = q.filter(Course.department.ilike(f"%{department.strip()}%"))
    if academic_year and academic_year.strip():
        q = q.filter(Course.academic_year.ilike(f"%{academic_year.strip()}%"))
    if search and search.strip():
        sq = f"%{search.strip()}%"
        q = q.filter((Course.name.ilike(sq)) | (Course.department.ilike(sq)) | (Course.division.ilike(sq)))

    courses = q.order_by(Course.is_legacy.asc(), desc(Course.created_at)).all()
    return [_serialize_course(db, c, current_user) for c in courses]


@router.post("/preview-students")
def preview_students_for_new_course(
    payload: CoursePreviewStudentsRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    """Preview eligible students from an existing class/course using roll numbers before creating a course/clan."""
    require_course_teacher(db, payload.source_course_id, current_user)
    norm_mode = "multiple" if payload.mode == "individual" and payload.roll_numbers_text else payload.mode
    return resolve_roll_number_selection(
        db,
        course_id=payload.source_course_id,
        mode=norm_mode,
        student_ids=payload.student_ids,
        roll_numbers=payload.roll_numbers_text,
        range_start=payload.range_start,
        range_end=payload.range_end,
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def create_course(
    payload: CourseCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    selected_students_with_rolls: List[Dict[str, Any]] = []
    if payload.source_course_id and payload.selection_mode:
        require_course_teacher(db, payload.source_course_id, current_user)
        norm_mode = "multiple" if payload.selection_mode == "individual" and payload.roll_numbers_text else payload.selection_mode
        resolved = resolve_roll_number_selection(
            db,
            course_id=payload.source_course_id,
            mode=norm_mode,
            student_ids=payload.student_ids,
            roll_numbers=payload.roll_numbers_text,
            range_start=payload.range_start,
            range_end=payload.range_end,
        )
        selected_students_with_rolls = resolved["eligible_students"]
        if not selected_students_with_rolls:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No eligible students matched the selected roll number criteria.",
            )

    c = Course(
        name=payload.name.strip(),
        academic_year=payload.academic_year.strip(),
        department=payload.department.strip(),
        division=payload.division.strip() if payload.division else None,
        semester=payload.semester.strip() if payload.semester else None,
        batch=payload.batch.strip() if payload.batch else None,
        academic_session=payload.academic_session.strip() if payload.academic_session else None,
        description=payload.description.strip() if payload.description else None,
        join_code=generate_join_code(db),
        status=payload.status,
        is_legacy=False,
        created_by=current_user.id,
        owner_id=current_user.id,
    )
    db.add(c)
    db.flush()
    db.add(
        CourseMembership(
            course_id=c.id,
            user_id=current_user.id,
            role="teacher",
            teacher_role="owner",
            enrollment_status="active",
        )
    )

    if selected_students_with_rolls:
        sids = [r["student_id"] for r in selected_students_with_rolls]
        enroll_students_in_course(db, c.id, sids)
        roll_entries = [
            {"student_id": r["student_id"], "roll_number": r["roll_number"]}
            for r in selected_students_with_rolls
            if r.get("roll_number")
        ]
        if roll_entries:
            bulk_assign_roll_numbers(db, course_id=c.id, entries=roll_entries)
    elif payload.student_ids:
        enroll_students_in_course(db, c.id, payload.student_ids)

    db.commit()
    db.refresh(c)
    audit(
        "course_created",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=c.id,
        name=c.name,
        department=c.department,
    )
    return _serialize_course(db, c, current_user)


@router.post("/join")
def join_course_by_code(
    payload: JoinCourseRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("student")),
):
    code = payload.join_code.strip().upper()
    course = db.query(Course).filter(Course.join_code == code, Course.status == "active").first()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid or inactive course enrollment code.")
    res = enroll_students_in_course(db, course.id, [current_user.id])
    db.commit()
    audit(
        "course_joined_by_code",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=course.id,
    )
    return {
        "course": _serialize_course(db, course, current_user, include_join_code=False),
        **res,
    }


@router.post("/migrate-legacy")
def run_legacy_migration(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Admin-only idempotent trigger to ensure the Legacy Department Pool course exists and is synced."""
    legacy = ensure_legacy_course_migration(db, actor_id=current_user.id)
    db.commit()
    if not legacy:
        return {"migrated": False, "message": "No active staff account available to own legacy course."}
    audit(
        "legacy_course_migrated",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=legacy.id,
    )
    return {"migrated": True, "course": _serialize_course(db, legacy, current_user)}


@router.get("/{course_id}")
def get_course_detail(
    course_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    course, _role = require_course_member(db, course_id, current_user)
    return _serialize_course(db, course, current_user)


@router.patch("/{course_id}")
def update_course(
    course_id: int,
    payload: CourseUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    course, role = require_course_teacher(db, course_id, current_user, require_edit=True)
    data = payload.model_dump(exclude_unset=True)
    if "status" in data and data["status"] != course.status and role not in ("admin", "owner"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the course owner or an administrator can archive or reactivate a course.",
        )
    for field in ("name", "academic_year", "department", "division", "semester", "batch", "academic_session", "description", "status"):
        if field in data:
            val = data[field]
            setattr(course, field, val.strip() if isinstance(val, str) else val)
    db.commit()
    db.refresh(course)
    audit(
        "course_updated",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=course.id,
        status=course.status,
    )
    return _serialize_course(db, course, current_user)


@router.delete("/{course_id}")
def archive_course(
    course_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    course, _role = require_course_teacher(db, course_id, current_user, require_owner=True)
    course.status = "archived"
    db.commit()
    audit(
        "course_archived",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=course.id,
    )
    return {"id": course.id, "status": "archived", "message": "Course archived. Student records and submissions are preserved."}


@router.post("/{course_id}/regenerate-join-code")
def regenerate_course_join_code(
    course_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    course, _role = require_course_teacher(db, course_id, current_user, require_edit=True)
    course.join_code = generate_join_code(db)
    db.commit()
    audit(
        "course_join_code_regenerated",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=course.id,
    )
    return {"course_id": course.id, "join_code": course.join_code}


# =========================================================
# 2. MULTIPLE TEACHERS & OWNERSHIP TRANSFER
# =========================================================

@router.get("/{course_id}/teachers")
def list_course_teachers(
    course_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    course, _role = require_course_teacher(db, course_id, current_user)
    rows = (
        db.query(CourseMembership, User)
        .join(User, User.id == CourseMembership.user_id)
        .filter(
            CourseMembership.course_id == course_id,
            CourseMembership.role == "teacher",
            CourseMembership.enrollment_status == "active",
        )
        .order_by(User.name.asc())
        .all()
    )
    return [
        {
            "user_id": u.id,
            "name": u.name,
            "email": u.email,
            "system_role": u.role,
            "teacher_role": "owner" if u.id == course.owner_id else (m.teacher_role or "editor"),
            "joined_at": m.joined_at,
        }
        for m, u in rows
    ]


@router.post("/{course_id}/teachers", status_code=status.HTTP_201_CREATED)
def add_course_teacher(
    course_id: int,
    payload: CourseTeacherAdd,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    course, _role = require_course_teacher(db, course_id, current_user, require_owner=True)
    target: Optional[User] = None
    if payload.user_id is not None:
        target = db.query(User).filter(User.id == payload.user_id).first()
    elif payload.email:
        target = db.query(User).filter(User.email == payload.email.strip().lower()).first()
    if not target or target.role not in ("teacher", "admin") or not target.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active teacher account not found.")

    mem = (
        db.query(CourseMembership)
        .filter(CourseMembership.course_id == course_id, CourseMembership.user_id == target.id)
        .first()
    )
    if mem:
        mem.role = "teacher"
        mem.teacher_role = "owner" if target.id == course.owner_id else payload.teacher_role
        mem.enrollment_status = "active"
    else:
        db.add(
            CourseMembership(
                course_id=course_id,
                user_id=target.id,
                role="teacher",
                teacher_role=payload.teacher_role,
                enrollment_status="active",
            )
        )
    db.commit()
    audit(
        "course_teacher_added",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=target.id,
        course_id=course_id,
        teacher_role=payload.teacher_role,
    )
    return {"course_id": course_id, "user_id": target.id, "name": target.name, "email": target.email, "teacher_role": payload.teacher_role}


@router.patch("/{course_id}/teachers/{user_id}")
def update_course_teacher_role(
    course_id: int,
    user_id: int,
    payload: CourseTeacherRoleUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    course, _role = require_course_teacher(db, course_id, current_user, require_owner=True)
    if user_id == course.owner_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot downgrade the course owner; transfer ownership first.")
    mem = (
        db.query(CourseMembership)
        .filter(
            CourseMembership.course_id == course_id,
            CourseMembership.user_id == user_id,
            CourseMembership.role == "teacher",
            CourseMembership.enrollment_status == "active",
        )
        .first()
    )
    if not mem:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Teacher membership not found.")
    mem.teacher_role = payload.teacher_role
    db.commit()
    audit(
        "course_teacher_role_updated",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=user_id,
        course_id=course_id,
        teacher_role=payload.teacher_role,
    )
    return {"course_id": course_id, "user_id": user_id, "teacher_role": mem.teacher_role}


@router.delete("/{course_id}/teachers/{user_id}")
def remove_course_teacher(
    course_id: int,
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    course, _role = require_course_teacher(db, course_id, current_user, require_owner=True)
    if user_id == course.owner_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot remove the course owner; transfer ownership first.")
    mem = (
        db.query(CourseMembership)
        .filter(
            CourseMembership.course_id == course_id,
            CourseMembership.user_id == user_id,
            CourseMembership.role == "teacher",
        )
        .first()
    )
    if not mem:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Teacher membership not found.")
    mem.enrollment_status = "removed"
    db.commit()
    audit(
        "course_teacher_removed",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=user_id,
        course_id=course_id,
    )
    return {"course_id": course_id, "user_id": user_id, "removed": True}


@router.post("/{course_id}/transfer-ownership")
def transfer_course_ownership(
    course_id: int,
    payload: CourseOwnershipTransfer,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    course, _role = require_course_teacher(db, course_id, current_user, require_owner=True)
    target = (
        db.query(User)
        .filter(User.id == payload.new_owner_id, User.role.in_(("teacher", "admin")), User.is_active.is_(True))
        .first()
    )
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target teacher/admin not found.")

    old_owner_id = course.owner_id
    course.owner_id = target.id

    old_mem = (
        db.query(CourseMembership)
        .filter(CourseMembership.course_id == course_id, CourseMembership.user_id == old_owner_id)
        .first()
    )
    if old_mem:
        old_mem.teacher_role = "editor"

    new_mem = (
        db.query(CourseMembership)
        .filter(CourseMembership.course_id == course_id, CourseMembership.user_id == target.id)
        .first()
    )
    if new_mem:
        new_mem.role = "teacher"
        new_mem.teacher_role = "owner"
        new_mem.enrollment_status = "active"
    else:
        db.add(
            CourseMembership(
                course_id=course_id,
                user_id=target.id,
                role="teacher",
                teacher_role="owner",
                enrollment_status="active",
            )
        )
    db.commit()
    audit(
        "course_ownership_transferred",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=target.id,
        course_id=course_id,
        previous_owner_id=old_owner_id,
    )
    return {"course_id": course_id, "owner_id": target.id, "owner_name": target.name}


# =========================================================
# 3. STUDENT ENROLLMENT MANAGEMENT
# =========================================================

@router.get("/{course_id}/students")
def list_course_students(
    course_id: int,
    search: Optional[str] = Query(None),
    roll_number: Optional[str] = Query(None),
    include_inactive: bool = Query(False),
    sort_by: str = Query("roll_number", pattern="^(roll_number|name|xp)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    course, _role = require_course_teacher(db, course_id, current_user)
    q = (
        db.query(CourseMembership, User)
        .join(User, User.id == CourseMembership.user_id)
        .filter(CourseMembership.course_id == course_id, CourseMembership.role == "student")
    )
    if not include_inactive:
        q = q.filter(CourseMembership.enrollment_status == "active")
    if roll_number and roll_number.strip():
        q = q.filter(CourseMembership.roll_number.ilike(f"%{roll_number.strip()}%"))

    rows = q.all()
    if search and search.strip():
        sq = search.strip().lower()
        sq_id = sq.replace("stu-", "").lstrip("0") if sq.startswith("stu-") else sq
        rows = [
            (m, u)
            for m, u in rows
            if sq in (u.name or "").lower()
            or sq in (u.email or "").lower()
            or (m.roll_number and sq in m.roll_number.lower())
            or sq == str(u.id)
            or (sq_id and sq_id == str(u.id))
            or sq in f"stu-{u.id:04d}"
        ]

    lb_map = {r["user_id"]: r for r in compute_course_xp_and_leaderboard(db, course_id, period="overall", show_email=True)}

    out = [
        {
            "membership_id": m.id,
            "user_id": u.id,
            "student_code": f"STU-{u.id:04d}",
            "name": u.name,
            "email": u.email,
            "roll_number": m.roll_number,
            "course_id": course.id,
            "course_name": course.name,
            "department": course.department,
            "academic_year": course.academic_year,
            "division": course.division,
            "enrollment_status": m.enrollment_status,
            "is_active": u.is_active is not False,
            "account_status": "deactivated" if u.is_active is False else ("active" if u.password_hash else "invited"),
            "joined_at": m.joined_at,
            "course_xp": lb_map.get(u.id, {}).get("xp", 0),
            "course_rank": lb_map.get(u.id, {}).get("rank"),
            "problems_solved": lb_map.get(u.id, {}).get("problems_solved", 0),
            "tests_completed": lb_map.get(u.id, {}).get("tests_completed", 0),
        }
        for m, u in rows
    ]
    if sort_by == "name":
        out.sort(key=lambda r: r["name"].lower())
    elif sort_by == "xp":
        out.sort(key=lambda r: (-r["course_xp"], roll_number_sort_key(r["roll_number"]), r["name"].lower()))
    else:
        out.sort(key=lambda r: (roll_number_sort_key(r["roll_number"]), r["name"].lower()))
    return out


@router.put("/{course_id}/students/{student_id}/roll-number")
def set_course_student_roll_number(
    course_id: int,
    student_id: int,
    payload: RollNumberUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    """Assign, edit, or clear a student's official academic roll number within this course/class/division."""
    require_course_teacher(db, course_id, current_user, require_edit=True)
    res = assign_student_roll_number(
        db,
        course_id=course_id,
        student_id=student_id,
        roll_number=payload.roll_number,
    )
    db.commit()
    audit(
        "student_roll_number_updated",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=student_id,
        course_id=course_id,
        previous_roll_number=res["previous_roll_number"],
        roll_number=res["roll_number"],
    )
    return res


@router.post("/{course_id}/students/roll-numbers/bulk")
def bulk_set_course_roll_numbers(
    course_id: int,
    payload: RollNumberBulkAssignRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    """Bulk assign or update roll numbers for students enrolled in this course/class/division."""
    require_course_teacher(db, course_id, current_user, require_edit=True)
    res = bulk_assign_roll_numbers(
        db,
        course_id=course_id,
        entries=[e.model_dump() for e in payload.entries],
    )
    db.commit()
    audit(
        "student_roll_numbers_bulk_updated",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=course_id,
        updated_count=res["updated_count"],
        error_count=res["error_count"],
    )
    return res


@router.post("/{course_id}/students/resolve-selection")
def preview_roll_number_selection(
    course_id: int,
    payload: ResolveSelectionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    """Preview eligible students for roll-number-based task assignment (individual | range | entire_class | multiple)."""
    require_course_teacher(db, course_id, current_user)
    raw_rolls = payload.roll_numbers if payload.roll_numbers is not None else payload.roll_numbers_text
    return resolve_roll_number_selection(
        db,
        course_id=course_id,
        mode=payload.mode,
        student_ids=payload.student_ids,
        roll_numbers=raw_rolls,
        range_start=payload.range_start,
        range_end=payload.range_end,
        activity_type=payload.activity_type,
        activity_id=payload.activity_id,
    )


@router.get("/{course_id}/available-students")
def search_available_students(
    course_id: int,
    search: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    """Search registered active students not currently enrolled in this course."""
    require_course_teacher(db, course_id, current_user, require_edit=True)
    enrolled_ids = set(get_course_student_ids(db, course_id, active_only=True))
    q = db.query(User).filter(User.role == "student", User.is_active.is_(True))
    if enrolled_ids:
        q = q.filter(~User.id.in_(enrolled_ids))
    if search and search.strip():
        sq = f"%{search.strip()}%"
        q = q.filter((User.name.ilike(sq)) | (User.email.ilike(sq)))
    users = q.order_by(User.name.asc()).limit(limit).all()
    return [{"id": u.id, "name": u.name, "email": u.email} for u in users]


@router.post("/{course_id}/students")
def enroll_course_students(
    course_id: int,
    payload: CourseStudentsEnrollRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    require_course_teacher(db, course_id, current_user, require_edit=True)
    res = enroll_students_in_course(db, course_id, payload.student_ids)
    db.commit()
    audit(
        "course_students_enrolled",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=course_id,
        enrolled=res["enrolled"],
        reactivated=res["reactivated"],
    )
    return {"course_id": course_id, **res}


@router.post("/{course_id}/students/import")
def import_course_students(
    course_id: int,
    payload: CourseStudentsImportRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    require_course_teacher(db, course_id, current_user, require_edit=True)
    res = import_students_from_file(db, course_id, payload.filename, payload.content_b64)
    db.commit()
    audit(
        "course_students_imported",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=course_id,
        enrolled=res["enrolled"],
        not_found=res["not_found_count"],
    )
    return {"course_id": course_id, **res}


@router.delete("/{course_id}/students/{student_id}")
def remove_course_student(
    course_id: int,
    student_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    require_course_teacher(db, course_id, current_user, require_edit=True)
    mem = (
        db.query(CourseMembership)
        .filter(
            CourseMembership.course_id == course_id,
            CourseMembership.user_id == student_id,
            CourseMembership.role == "student",
        )
        .first()
    )
    if not mem:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student is not enrolled in this course.")
    mem.enrollment_status = "removed"
    db.commit()
    audit(
        "course_student_removed",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=student_id,
        course_id=course_id,
    )
    return {"course_id": course_id, "student_id": student_id, "enrollment_status": "removed"}


@router.post("/{course_id}/students/{student_id}/transfer")
def transfer_course_student(
    course_id: int,
    student_id: int,
    payload: CourseStudentTransferRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    if payload.target_course_id == course_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Target course must be different from source course.")
    require_course_teacher(db, course_id, current_user, require_edit=True)
    require_course_teacher(db, payload.target_course_id, current_user, require_edit=True)

    mem = (
        db.query(CourseMembership)
        .filter(
            CourseMembership.course_id == course_id,
            CourseMembership.user_id == student_id,
            CourseMembership.role == "student",
            CourseMembership.enrollment_status == "active",
        )
        .first()
    )
    if not mem:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active student enrollment not found in source course.")

    mem.enrollment_status = "transferred"
    enroll_students_in_course(db, payload.target_course_id, [student_id])
    db.commit()
    audit(
        "course_student_transferred",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=student_id,
        source_course_id=course_id,
        target_course_id=payload.target_course_id,
    )
    return {
        "student_id": student_id,
        "source_course_id": course_id,
        "target_course_id": payload.target_course_id,
        "transferred": True,
    }


# =========================================================
# 4. COURSE ACTIVITIES (PROBLEMS, ASSIGNMENTS, PRACTICALS, TESTS)
# =========================================================

@router.get("/{course_id}/activities")
def list_course_activities(
    course_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    import main as main_mod

    course, member_role = require_course_member(db, course_id, current_user)
    is_staff = member_role != "student"
    act_ids = get_course_activity_ids(db, course_id)

    problems = (
        db.query(Problem)
        .filter(Problem.id.in_(act_ids["problem"]), Problem.archived_at.is_(None))
        .all()
        if act_ids["problem"]
        else []
    )
    assignments = (
        db.query(Assignment)
        .filter(Assignment.id.in_(act_ids["assignment"]), Assignment.archived_at.is_(None))
        .order_by(desc(Assignment.created_at))
        .all()
        if act_ids["assignment"]
        else []
    )
    practicals = (
        db.query(AcademicPractical)
        .filter(AcademicPractical.id.in_(act_ids["practical"]), AcademicPractical.archived_at.is_(None))
        .order_by(AcademicPractical.practical_number.asc())
        .all()
        if act_ids["practical"]
        else []
    )
    tests = (
        db.query(CodingTest)
        .filter(CodingTest.id.in_(act_ids["coding_test"]), CodingTest.archived_at.is_(None))
        .order_by(desc(CodingTest.created_at))
        .all()
        if act_ids["coding_test"]
        else []
    )

    sid = None if is_staff else current_user.id
    return {
        "course_id": course.id,
        "problems": [main_mod._build_public_problem_response(p) for p in problems],
        "assignments": [main_mod._build_assignment_response(a, db=db, student_id=sid, include_students=is_staff) for a in assignments],
        "practicals": [main_mod._build_practical_response(p, db, student_id=sid, include_student_list=is_staff) for p in practicals],
        "coding_tests": [main_mod._build_coding_test_response(t, student_id=sid, hide_problems_before_start=not is_staff, db=db) for t in tests],
    }


@router.post("/{course_id}/activities", status_code=status.HTTP_201_CREATED)
def attach_course_activity(
    course_id: int,
    payload: CourseActivityAttachRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    require_course_teacher(db, course_id, current_user, require_edit=True)
    model_map = {
        "problem": Problem,
        "assignment": Assignment,
        "practical": AcademicPractical,
        "coding_test": CodingTest,
    }
    model_cls = model_map[payload.activity_type]
    obj = db.query(model_cls).filter(model_cls.id == payload.activity_id, model_cls.archived_at.is_(None)).first()
    if not obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{payload.activity_type} not found or archived.")

    sids = attach_activity_to_courses(
        db,
        course_ids=[course_id],
        activity_type=payload.activity_type,
        activity_id=payload.activity_id,
        actor=current_user,
        deadline_override=payload.deadline_override,
    )
    db.commit()
    audit(
        "course_activity_attached",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=payload.activity_id,
        course_id=course_id,
        activity_type=payload.activity_type,
    )
    return {
        "course_id": course_id,
        "activity_type": payload.activity_type,
        "activity_id": payload.activity_id,
        "assigned_students_count": len(sids),
    }


@router.delete("/{course_id}/activities/{activity_type}/{activity_id}")
def detach_course_activity(
    course_id: int,
    activity_type: str,
    activity_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    require_course_teacher(db, course_id, current_user, require_edit=True)
    if activity_type not in VALID_COURSE_ACTIVITY_TYPES:
        raise HTTPException(status_code=400, detail="Invalid activity_type.")
    row = (
        db.query(CourseActivity)
        .filter(
            CourseActivity.course_id == course_id,
            CourseActivity.activity_type == activity_type,
            CourseActivity.activity_id == activity_id,
        )
        .first()
    )
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Activity mapping not found.")
    db.delete(row)
    db.commit()
    audit(
        "course_activity_detached",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=activity_id,
        course_id=course_id,
        activity_type=activity_type,
    )
    return {"detached": True}


# =========================================================
# 5. COURSE LEADERBOARD, ANALYTICS & REPORT EXPORTS
# =========================================================

@router.get("/{course_id}/leaderboard")
def get_course_leaderboard(
    course_id: int,
    period: str = Query("overall", pattern="^(overall|weekly|monthly)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    course, member_role = require_course_member(db, course_id, current_user)
    show_email = member_role != "student"
    entries = compute_course_xp_and_leaderboard(db, course_id, period=period, show_email=show_email)
    return {
        "course_id": course.id,
        "course_name": course.name,
        "period": period,
        "entries": entries,
    }


@router.get("/{course_id}/analytics")
def get_course_analytics(
    course_id: int,
    period: str = Query("monthly", pattern="^(weekly|monthly|custom)$"),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    student_id: Optional[int] = Query(None),
    assignment_id: Optional[int] = Query(None),
    practical_id: Optional[int] = Query(None),
    coding_test_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    require_course_teacher(db, course_id, current_user)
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
    )


@router.get("/{course_id}/analytics/student/{student_id}")
def get_course_student_analytics(
    course_id: int,
    student_id: int,
    period: str = Query("monthly", pattern="^(weekly|monthly|custom)$"),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    require_course_teacher(db, course_id, current_user)
    enrolled_ids = set(get_course_student_ids(db, course_id, active_only=False))
    if student_id not in enrolled_ids:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student is not enrolled in this course.")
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
    )


@router.get("/{course_id}/my-analytics")
def get_my_course_analytics(
    course_id: int,
    period: str = Query("monthly", pattern="^(weekly|monthly|custom)$"),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("student")),
):
    require_course_member(db, course_id, current_user)
    return build_student_analytics(
        db,
        current_user,
        period=period,
        start_date=start_date,
        end_date=end_date,
        include_activity_records=True,
        course_id=course_id,
    )


@router.get("/{course_id}/reports/export")
def export_course_report(
    course_id: int,
    request: Request,
    category: str = Query(..., pattern="^(student_records|class_records|student_report|class_report)$"),
    format: str = Query("xlsx", pattern="^(xlsx|csv|csv_zip|pdf|docx)$"),
    student_id: Optional[int] = Query(None),
    period: str = Query("monthly", pattern="^(weekly|monthly|custom)$"),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    activity_type: Optional[str] = Query(None, pattern="^(coding_test|assignment|practical)$"),
    submission_status: Optional[str] = Query(None),
    include_charts: bool = Query(True),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    require_course_teacher(db, course_id, current_user)
    if category in ("student_records", "student_report"):
        if student_id is None:
            raise HTTPException(status_code=400, detail="student_id is required for individual student exports.")
        if student_id not in set(get_course_student_ids(db, course_id, active_only=False)):
            raise HTTPException(status_code=404, detail="Student is not enrolled in this course.")
        student = db.query(User).filter(User.id == student_id, User.role == "student").first()
        if not student:
            raise HTTPException(status_code=404, detail="Student not found.")
        data = build_detailed_student_report_data(
            db,
            student=student,
            generated_by=current_user,
            course_id=course_id,
            period=period,
            start_date=start_date,
            end_date=end_date,
            activity_type=activity_type,
            submission_status=submission_status,
        )
    else:
        data = build_detailed_class_report_data(
            db,
            generated_by=current_user,
            course_id=course_id,
            student_id=student_id,
            period=period,
            start_date=start_date,
            end_date=end_date,
            activity_type=activity_type,
            submission_status=submission_status,
        )

    file_bytes, media_type, filename = generate_export_file(
        category=category,
        fmt=format,
        analytics_data=data,
        include_charts=include_charts,
    )
    audit(
        "course_report_exported",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=student_id or course_id,
        course_id=course_id,
        category=category,
        format=format,
        filename=filename,
    )
    return Response(
        content=file_bytes,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )
