"""Deadline Penalty Management & Student Penalty Transparency Router."""
from __future__ import annotations

from datetime import datetime
import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.audit import audit
from app.auth import get_current_user, require_teacher
from app.database import get_db
from app.models import (
    AcademicPractical,
    Assignment,
    CodingTest,
    PenaltyEvent,
    StudentPenalty,
    User,
)
from app.rate_limit import client_ip
from app.services.courses import get_teacher_scoped_student_ids
from app.services.penalties import (
    VALID_ACTIVITY_TYPES,
    excuse_penalty,
    get_policy,
    policy_to_dict,
    resolve_activity_titles,
    serialize_student_penalty,
    sync_activity_penalties,
    sync_all_overdue_penalties,
    unexcuse_penalty,
    upsert_policy,
)

router = APIRouter(tags=["Deadline Penalties"])


class PenaltyPolicyPayload(BaseModel):
    enabled: bool = False
    grace_minutes: int = Field(0, ge=0, le=10080)
    penalty_percent: float = Field(5.0, ge=0.0, le=100.0)
    period_hours: float = Field(24.0, ge=0.25, le=720.0)
    max_penalty_percent: float = Field(25.0, ge=0.0, le=100.0)
    xp_penalty_per_period: int = Field(0, ge=0, le=500)
    max_xp_penalty: int = Field(0, ge=0, le=1000)
    missed_xp_penalty: int = Field(0, ge=0, le=1000)
    allow_late_submission: bool = True
    final_deadline: Optional[datetime] = None


class PenaltyExcuseRequest(BaseModel):
    reason: Optional[str] = Field(None, max_length=255)


def _ensure_activity_exists(db: Session, activity_type: str, activity_id: int):
    if activity_type not in VALID_ACTIVITY_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid activity_type '{activity_type}'. Must be one of: {', '.join(VALID_ACTIVITY_TYPES)}.",
        )
    model_map = {
        "assignment": Assignment,
        "practical": AcademicPractical,
        "coding_test": CodingTest,
    }
    obj = db.query(model_map[activity_type]).filter(model_map[activity_type].id == activity_id).first()
    if not obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{activity_type.replace('_', ' ').title()} not found.")
    return obj


@router.get("/activities/{activity_type}/{activity_id}/penalty-settings")
def get_activity_penalty_settings(
    activity_type: str,
    activity_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _ensure_activity_exists(db, activity_type, activity_id)
    pol = get_policy(db, activity_type, activity_id)
    return policy_to_dict(pol, activity_type, activity_id)


@router.put("/activities/{activity_type}/{activity_id}/penalty-settings")
def update_activity_penalty_settings(
    activity_type: str,
    activity_id: int,
    payload: PenaltyPolicyPayload,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    _ensure_activity_exists(db, activity_type, activity_id)
    pol = upsert_policy(
        db,
        activity_type,
        activity_id,
        payload.model_dump(),
        actor_id=current_user.id,
    )
    sync_activity_penalties(db, activity_type, activity_id)
    db.commit()
    db.refresh(pol)
    audit(
        "penalty_policy_updated",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=activity_id,
        activity_type=activity_type,
        enabled=pol.enabled,
    )
    return policy_to_dict(pol, activity_type, activity_id)


@router.get("/activities/{activity_type}/{activity_id}/penalties")
def list_activity_penalties(
    activity_type: str,
    activity_id: int,
    db: Session = Depends(get_db),
    _teacher: User = Depends(require_teacher),
):
    _ensure_activity_exists(db, activity_type, activity_id)
    sync_activity_penalties(db, activity_type, activity_id)
    db.commit()

    rows = (
        db.query(StudentPenalty)
        .filter(
            StudentPenalty.activity_type == activity_type,
            StudentPenalty.activity_id == activity_id,
        )
        .order_by(desc(StudentPenalty.updated_at), desc(StudentPenalty.id))
        .all()
    )
    sids = [r.student_id for r in rows]
    users = {u.id: u for u in db.query(User).filter(User.id.in_(sids)).all()} if sids else {}
    titles = resolve_activity_titles(db, rows)
    return [
        serialize_student_penalty(
            r,
            activity_title=titles.get((r.activity_type, r.activity_id)),
            student_name=users[r.student_id].name if r.student_id in users else None,
            student_email=users[r.student_id].email if r.student_id in users else None,
        )
        for r in rows
    ]


@router.post("/penalties/sync")
def trigger_penalty_sync(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    synced = sync_all_overdue_penalties(db)
    db.commit()
    audit(
        "penalties_synced",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        synced_count=synced,
    )
    return {"synced_records": synced}


@router.post("/penalties/{penalty_id}/excuse")
def excuse_student_penalty(
    penalty_id: int,
    payload: PenaltyExcuseRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    sp = db.query(StudentPenalty).filter(StudentPenalty.id == penalty_id).first()
    if not sp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Penalty record not found.")
    allowed_sids = get_teacher_scoped_student_ids(db, current_user)
    if allowed_sids is not None and sp.student_id not in set(allowed_sids):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to manage this student's penalty.")
    excuse_penalty(db, sp, actor_id=current_user.id, reason=payload.reason)
    db.commit()
    db.refresh(sp)
    audit(
        "penalty_excused",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=sp.student_id,
        penalty_id=sp.id,
        activity_type=sp.activity_type,
        activity_id=sp.activity_id,
    )
    titles = resolve_activity_titles(db, [sp])
    stu = db.query(User).filter(User.id == sp.student_id).first()
    return serialize_student_penalty(
        sp,
        activity_title=titles.get((sp.activity_type, sp.activity_id)),
        student_name=stu.name if stu else None,
        student_email=stu.email if stu else None,
    )


@router.post("/penalties/{penalty_id}/unexcuse")
def unexcuse_student_penalty(
    penalty_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    sp = db.query(StudentPenalty).filter(StudentPenalty.id == penalty_id).first()
    if not sp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Penalty record not found.")
    allowed_sids = get_teacher_scoped_student_ids(db, current_user)
    if allowed_sids is not None and sp.student_id not in set(allowed_sids):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to manage this student's penalty.")
    unexcuse_penalty(db, sp, actor_id=current_user.id)
    db.commit()
    db.refresh(sp)
    audit(
        "penalty_unexcused",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=sp.student_id,
        penalty_id=sp.id,
    )
    titles = resolve_activity_titles(db, [sp])
    stu = db.query(User).filter(User.id == sp.student_id).first()
    return serialize_student_penalty(
        sp,
        activity_title=titles.get((sp.activity_type, sp.activity_id)),
        student_name=stu.name if stu else None,
        student_email=stu.email if stu else None,
    )


@router.get("/penalties/{penalty_id}/events")
def get_penalty_events(
    penalty_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    sp = db.query(StudentPenalty).filter(StudentPenalty.id == penalty_id).first()
    if not sp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Penalty record not found.")
    is_staff = current_user.role in ("teacher", "admin")
    if not is_staff and sp.student_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to view this penalty history.")
    if is_staff:
        allowed_sids = get_teacher_scoped_student_ids(db, current_user)
        if allowed_sids is not None and sp.student_id not in set(allowed_sids):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to view this student's penalty history.")
    events = (
        db.query(PenaltyEvent)
        .filter(PenaltyEvent.student_penalty_id == penalty_id)
        .order_by(PenaltyEvent.id.asc())
        .all()
    )
    actor_ids = {e.actor_id for e in events if e.actor_id}
    actors = {u.id: u.name for u in db.query(User).filter(User.id.in_(actor_ids)).all()} if actor_ids else {}
    out = []
    for e in events:
        try:
            detail_obj = json.loads(e.detail) if e.detail else {}
        except Exception:
            detail_obj = {"raw": e.detail}
        out.append(
            {
                "id": e.id,
                "event_type": e.event_type,
                "actor_id": e.actor_id,
                "actor_name": actors.get(e.actor_id, "System") if e.actor_id else "System",
                "detail": detail_obj,
                "created_at": e.created_at,
            }
        )
    return out


@router.get("/student/penalties")
def get_student_penalties(
    student_id: Optional[int] = Query(None),
    include_cleared: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Returns deadline penalties for the authenticated student (students can ONLY ever see their own;
    any student_id query param is ignored for students). Teachers/admins may pass student_id.
    """
    is_staff = current_user.role in ("teacher", "admin")
    target_sid = student_id if (is_staff and student_id is not None) else current_user.id
    if is_staff and student_id is not None:
        allowed_sids = get_teacher_scoped_student_ids(db, current_user)
        if allowed_sids is not None and student_id not in set(allowed_sids):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to view this student's penalties.")

    sync_all_overdue_penalties(db, student_id=target_sid)
    db.commit()

    q = db.query(StudentPenalty).filter(StudentPenalty.student_id == target_sid)
    if not include_cleared:
        q = q.filter(StudentPenalty.status != "cleared")
    rows = q.order_by(desc(StudentPenalty.updated_at), desc(StudentPenalty.id)).all()

    titles = resolve_activity_titles(db, rows)
    stu = db.query(User).filter(User.id == target_sid).first()
    items = [
        serialize_student_penalty(
            r,
            activity_title=titles.get((r.activity_type, r.activity_id)),
            student_name=stu.name if stu else None,
            student_email=stu.email if stu else None,
        )
        for r in rows
    ]

    active = [r for r in rows if not r.excused and r.status in ("late", "missed")]
    late_count = sum(1 for r in active if r.status == "late")
    missed_count = sum(1 for r in active if r.status == "missed")
    excused_count = sum(1 for r in rows if r.excused)
    total_penalty_marks = round(sum(float(r.penalty_marks or 0.0) for r in active), 2)
    total_xp_deducted = sum(int(r.xp_deduction or 0) for r in active)

    return {
        "student_id": target_sid,
        "summary": {
            "total_penalties": len(active),
            "late_count": late_count,
            "missed_count": missed_count,
            "excused_count": excused_count,
            "total_penalty_marks": total_penalty_marks,
            "total_xp_deducted": total_xp_deducted,
        },
        "items": items,
    }
