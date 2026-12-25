"""Admin user management (Phase 4). All endpoints are admin-only.

Rules enforced here (and covered by tests/security/test_admin_user_management.py):
  * only active admins can call these endpoints (require_admin);
  * nobody can change their own role or deactivate themselves;
  * roles are changed between student <-> teacher only; admin accounts are created/promoted by the
    operator CLI (scripts/manage_users.py) so a compromised admin session cannot mint admins;
  * the last active administrator can never be deactivated or demoted;
  * deactivation bumps token_version (existing tokens die) and keeps ALL academic records.
"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.audit import audit
from app.auth import require_admin, require_teacher
from app.database import get_db
from app.models import Submission, User
from app.rate_limit import client_ip
from app.services.courses import enroll_students_in_course, get_authorized_course_ids, get_course_or_404, require_course_teacher
from app.services.data_management import permanently_delete_students, preview_students_impact
from app.services.roll_numbers import assign_student_roll_number, get_student_roll_map
from app.services.student_onboarding import (
    SAMPLE_CSV_TEMPLATE,
    confirm_bulk_student_import,
    preview_bulk_student_import,
)

router = APIRouter(prefix="/admin/users", tags=["Admin User Management"])

ASSIGNABLE_ROLES = ("student", "teacher")


class AdminUserEntry(BaseModel):
    id: int
    name: str
    email: str
    role: str
    is_active: bool
    account_status: str  # active | deactivated | invited | invite_expired | not_invited
    roll_number: Optional[str] = None
    course_id: Optional[int] = None
    course_name: Optional[str] = None
    academic_year: Optional[str] = None
    division: Optional[str] = None
    department: Optional[str] = None
    created_at: Optional[datetime] = None
    deactivated_at: Optional[datetime] = None
    submission_count: int = 0


class AdminEnrollStudentRequest(BaseModel):
    course_id: int
    roll_number: str = Field(..., min_length=1, max_length=40)


class AdminUserList(BaseModel):
    total: int
    items: List[AdminUserEntry]


class RoleChange(BaseModel):
    role: str = Field(..., pattern="^(student|teacher)$")


class BulkStudentImportRequest(BaseModel):
    filename: str = Field(..., min_length=1, max_length=255)
    content_b64: str = Field(..., min_length=4)
    default_course_id: Optional[int] = None
    column_mapping: Optional[Dict[str, str]] = None
    send_invites: bool = False


def _status_of(u: User) -> str:
    if u.is_active is False:
        return "deactivated"
    if u.password_hash:
        return "active"
    if not u.invite_token_hash:
        return "not_invited"
    if u.invite_expires_at and u.invite_expires_at < datetime.utcnow():
        return "invite_expired"
    return "invited"


def _entry(u: User, submissions: int = 0, roll_info: Optional[dict] = None) -> AdminUserEntry:
    ri = roll_info or {}
    return AdminUserEntry(
        id=u.id, name=u.name, email=u.email, role=u.role, is_active=u.is_active is not False,
        account_status=_status_of(u),
        roll_number=ri.get("roll_number"),
        course_id=ri.get("course_id"),
        course_name=ri.get("course_name"),
        academic_year=ri.get("academic_year"),
        division=ri.get("division"),
        department=ri.get("department"),
        created_at=u.created_at, deactivated_at=u.deactivated_at,
        submission_count=submissions,
    )


def _get_target(db: Session, user_id: int) -> User:
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    return target


def _active_admin_count(db: Session) -> int:
    return db.query(User).filter(User.role == "admin", User.is_active.is_(True)).count()


def _forbid_self(admin: User, target: User, action: str) -> None:
    if admin.id == target.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"You cannot {action} your own account.")


def _forbid_last_admin(db: Session, target: User, action: str) -> None:
    if target.role == "admin" and target.is_active is not False and _active_admin_count(db) <= 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot {action} the last active administrator.",
        )


@router.get("", response_model=AdminUserList)
def list_users(
    search: Optional[str] = Query(None, max_length=100),
    role: Optional[str] = Query(None, pattern="^(student|teacher|admin)$"),
    account_status: Optional[str] = Query(None, alias="status", pattern="^(active|deactivated)$"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    """Search by name/email/role text; filter by role and active/deactivated state."""
    q = db.query(User)
    if role:
        q = q.filter(User.role == role)
    if account_status == "active":
        q = q.filter(User.is_active.is_(True))
    elif account_status == "deactivated":
        q = q.filter(User.is_active.is_(False))
    if search and search.strip():
        like = f"%{search.strip()}%"
        q = q.filter(or_(User.name.ilike(like), User.email.ilike(like), User.role.ilike(like)))
    total = q.count()
    rows = q.order_by(User.id.asc()).offset(skip).limit(limit).all()
    ids = [u.id for u in rows]
    counts = dict(
        db.query(Submission.user_id, func.count(Submission.id)).filter(Submission.user_id.in_(ids)).group_by(Submission.user_id).all()
    ) if ids else {}
    stu_ids = [u.id for u in rows if u.role == "student"]
    roll_map = get_student_roll_map(db, stu_ids) if stu_ids else {}
    return AdminUserList(total=total, items=[_entry(u, counts.get(u.id, 0), roll_map.get(u.id)) for u in rows])


@router.post("/{user_id}/enroll", response_model=AdminUserEntry)
def enroll_student_with_roll_number(
    user_id: int,
    body: AdminEnrollStudentRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Admin-only: enroll an existing student into an academic class/course and assign their official roll number."""
    target = _get_target(db, user_id)
    if target.role != "student":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only student accounts can be enrolled with roll numbers.")
    course = get_course_or_404(db, body.course_id)
    enroll_students_in_course(db, course.id, [target.id])
    res = assign_student_roll_number(
        db,
        course_id=course.id,
        student_id=target.id,
        roll_number=body.roll_number,
    )
    db.commit()
    db.refresh(target)
    audit(
        "admin_student_enrolled_roll_number",
        ip=client_ip(request),
        actor_id=admin.id,
        actor_role=admin.role,
        target_id=target.id,
        course_id=course.id,
        roll_number=res["roll_number"],
    )
    n = db.query(func.count(Submission.id)).filter(Submission.user_id == target.id).scalar() or 0
    ri = get_student_roll_map(db, [target.id], course_id=course.id).get(target.id)
    return _entry(target, n, ri)


@router.get("/{user_id}", response_model=AdminUserEntry)
def get_user(user_id: int, db: Session = Depends(get_db), _admin: User = Depends(require_admin)):
    u = _get_target(db, user_id)
    n = db.query(func.count(Submission.id)).filter(Submission.user_id == u.id).scalar() or 0
    return _entry(u, n)


@router.patch("/{user_id}/role", response_model=AdminUserEntry)
def change_role(
    user_id: int,
    body: RoleChange,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Promote student -> teacher or demote teacher -> student."""
    target = _get_target(db, user_id)
    _forbid_self(admin, target, "change the role of")
    if target.role == "admin":
        # Covers the last-admin rule too: admin roles are never changed through the API.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator roles can only be changed with the operator CLI (scripts/manage_users.py).",
        )
    if target.role == body.role:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"User is already a {body.role}.")
    old = target.role
    target.role = body.role
    target.token_version = int(target.token_version or 0) + 1  # force re-login with the new role
    db.commit()
    db.refresh(target)
    audit("admin_role_changed", ip=client_ip(request), actor_id=admin.id, actor_role=admin.role,
          target_id=target.id, old_role=old, new_role=target.role)
    return _entry(target)


@router.post("/{user_id}/deactivate", response_model=AdminUserEntry)
def deactivate_user(user_id: int, request: Request, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    target = _get_target(db, user_id)
    _forbid_self(admin, target, "deactivate")
    _forbid_last_admin(db, target, "deactivate")
    if target.is_active is False:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="User is already deactivated.")
    target.is_active = False
    target.deactivated_at = datetime.utcnow()
    target.token_version = int(target.token_version or 0) + 1  # revoke every existing session
    target.invite_token_hash = None  # a pending invite / reset code must not outlive the deactivation
    target.invite_expires_at = None
    db.commit()
    db.refresh(target)
    audit("admin_user_deactivated", ip=client_ip(request), actor_id=admin.id, actor_role=admin.role,
          target_id=target.id, target_role=target.role)
    return _entry(target)


@router.post("/{user_id}/reactivate", response_model=AdminUserEntry)
def reactivate_user(user_id: int, request: Request, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    target = _get_target(db, user_id)
    if target.is_active is not False:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="User is already active.")
    target.is_active = True
    target.deactivated_at = None
    db.commit()
    db.refresh(target)
    audit("admin_user_reactivated", ip=client_ip(request), actor_id=admin.id, actor_role=admin.role,
          target_id=target.id, target_role=target.role)
    return _entry(target)


@router.get("/{user_id}/deletion-preview")
def get_student_deletion_preview(
    user_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Admin-only: inspect all dependent records before permanently deleting a student."""
    target = _get_target(db, user_id)
    _forbid_self(admin, target, "delete")
    if target.role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permanent deletion through this endpoint is restricted to student accounts only.",
        )
    return preview_students_impact(db, [target.id])


@router.delete("/{user_id}")
def delete_student_permanently(
    user_id: int,
    request: Request,
    confirm_email: Optional[str] = Query(None, description="Student email to confirm permanent deletion"),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """
    Admin-only permanent deletion of ONE student account and all dependent records in FK order.
    Never allows deleting self, teachers, admins, or shared coding problems.
    """
    target = _get_target(db, user_id)
    _forbid_self(admin, target, "delete")
    if target.role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only student accounts can be permanently deleted via this endpoint. Deactivate staff accounts instead.",
        )
    if confirm_email is not None and confirm_email.strip().lower() != target.email.strip().lower():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Confirmation email does not match the student's email address.",
        )

    target_name, target_email = target.name, target.email
    try:
        deleted_counts = permanently_delete_students(db, [target.id])
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete student (transaction rolled back): {exc}",
        )

    audit(
        "admin_student_permanently_deleted",
        ip=client_ip(request),
        actor_id=admin.id,
        actor_role=admin.role,
        target_id=user_id,
        student_name=target_name,
        student_email=target_email,
        deleted_counts=deleted_counts,
    )
    return {
        "deleted": True,
        "user_id": user_id,
        "student_name": target_name,
        "deleted_counts": deleted_counts,
    }


@router.get("/bulk-import/template")
def download_bulk_student_template(
    _staff: User = Depends(require_teacher),
):
    """Download a sample CSV template for bulk student onboarding."""
    return Response(
        content=SAMPLE_CSV_TEMPLATE,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="codeclan_student_import_template.csv"'},
    )


@router.post("/bulk-import/preview")
def preview_bulk_student_onboarding(
    payload: BulkStudentImportRequest,
    db: Session = Depends(get_db),
    staff: User = Depends(require_teacher),
):
    """Preview and validate a CSV/XLSX student onboarding file before committing any changes."""
    auth_cids = None
    if (staff.role or "").lower() != "admin":
        if payload.default_course_id is not None:
            require_course_teacher(db, payload.default_course_id, staff, min_role="editor")
        auth_cids = set(get_authorized_course_ids(db, staff, include_archived=False))
    return preview_bulk_student_import(
        db,
        filename=payload.filename,
        content_b64=payload.content_b64,
        default_course_id=payload.default_course_id,
        column_mapping=payload.column_mapping,
        authorized_course_ids=auth_cids,
    )


@router.post("/bulk-import/confirm")
def confirm_bulk_student_onboarding(
    payload: BulkStudentImportRequest,
    request: Request,
    db: Session = Depends(get_db),
    staff: User = Depends(require_teacher),
):
    """Confirm bulk student onboarding: create passwordless invited students, enroll with roll numbers, optionally email invites."""
    auth_cids = None
    if (staff.role or "").lower() != "admin":
        if payload.default_course_id is not None:
            require_course_teacher(db, payload.default_course_id, staff, min_role="editor")
        auth_cids = set(get_authorized_course_ids(db, staff, include_archived=False))
    result = confirm_bulk_student_import(
        db,
        filename=payload.filename,
        content_b64=payload.content_b64,
        default_course_id=payload.default_course_id,
        column_mapping=payload.column_mapping,
        send_invites=payload.send_invites,
        authorized_course_ids=auth_cids,
    )
    audit(
        "bulk_student_import_confirmed",
        ip=client_ip(request),
        actor_id=staff.id,
        actor_role=staff.role,
        db=db,
        created_count=result["created_count"],
        enrolled_existing_count=result["enrolled_existing_count"],
        skipped_invalid_count=result["skipped_invalid_count"],
        emails_sent=result["emails_sent"],
    )
    db.commit()
    return result
