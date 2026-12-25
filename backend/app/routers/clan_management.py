"""Admin Clan Management & Permanent Clan Deletion Router (Strictly Admin-only)."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Dict, List, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.audit import audit
from app.auth import require_admin
from app.database import get_db
from app.models import ClanDeletionJob, Course, User
from app.rate_limit import client_ip
from app.services.clan_management import (
    execute_permanent_clan_deletion,
    list_admin_clans,
    preview_clan_deletion_impact,
)
from app.services.report_data import build_detailed_class_report_data

router = APIRouter(prefix="/admin/clans", tags=["Admin Clan Management"])


class PermanentClanDeleteRequest(BaseModel):
    backup_id: str = Field(..., min_length=4, max_length=200)
    report_export_ref: str = Field(..., min_length=4, max_length=200)
    confirmation_phrase: str = Field(..., min_length=4, max_length=100)
    include_shared_students: bool = False


@router.get("")
def get_admin_clans(
    search: Optional[str] = Query(None),
    academic_year: Optional[str] = Query(None),
    division: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> List[Dict[str, Any]]:
    return list_admin_clans(
        db,
        search=search,
        academic_year=academic_year,
        division=division,
        status_filter=status_filter,
    )


@router.get("/{course_id}/deletion-preview")
def get_clan_deletion_preview(
    course_id: int,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> Dict[str, Any]:
    return preview_clan_deletion_impact(db, course_id)


@router.post("/{course_id}/archive")
def archive_clan(
    course_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> Dict[str, Any]:
    course = db.query(Course).filter(Course.id == course_id).first()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clan not found.")
    course.status = "archived"
    audit(
        "clan_archived",
        ip=client_ip(request),
        actor_id=admin.id,
        actor_role=admin.role,
        target_id=course.id,
        db=db,
        clan_name=course.name,
    )
    db.commit()
    return {"id": course.id, "name": course.name, "status": course.status, "message": "Clan archived successfully."}


@router.post("/{course_id}/export-report")
def export_clan_academic_report(
    course_id: int,
    request: Request,
    format: str = Query("xlsx", pattern="^(xlsx|csv|pdf|docx)$"),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """
    Generate and download a complete academic report for the clan prior to deletion.
    Returns `X-Report-Export-Ref` header so the deletion workflow can record and enforce
    mandatory report generation in the audit log.
    """
    course = db.query(Course).filter(Course.id == course_id).first()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clan not found.")

    from app.services.report_export import generate_export_file

    report_data = build_detailed_class_report_data(
        db,
        course_id=course.id,
        period="overall",
        generated_by=admin,
    )
    content, media_type, filename = generate_export_file(
        category="class_report",
        fmt=format,
        analytics_data=report_data,
    )
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    export_ref = f"CLAN-{course.id}-EXPORT-{ts}-{uuid.uuid4().hex[:6].upper()}.{format}"

    audit(
        "clan_academic_report_exported",
        ip=client_ip(request),
        actor_id=admin.id,
        actor_role=admin.role,
        target_id=course.id,
        db=db,
        clan_name=course.name,
        format=format,
        report_export_ref=export_ref,
        size_bytes=len(content),
    )
    db.commit()

    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Report-Export-Ref": export_ref,
            "Access-Control-Expose-Headers": "X-Report-Export-Ref, Content-Disposition",
        },
    )


@router.post("/{course_id}/delete")
def permanently_delete_clan(
    course_id: int,
    payload: PermanentClanDeleteRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> Dict[str, Any]:
    return execute_permanent_clan_deletion(
        db,
        course_id=course_id,
        actor=admin,
        backup_id=payload.backup_id,
        report_export_ref=payload.report_export_ref,
        confirmation_phrase=payload.confirmation_phrase,
        include_shared_students=payload.include_shared_students,
        ip=client_ip(request),
    )


@router.get("/deletion-jobs/{job_id}")
def get_clan_deletion_job(
    job_id: int,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> Dict[str, Any]:
    job = db.query(ClanDeletionJob).filter(ClanDeletionJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deletion job not found.")
    return {
        "id": job.id,
        "course_id": job.course_id,
        "clan_name": job.clan_name,
        "status": job.status,
        "current_stage": job.current_stage,
        "completed_stages": json.loads(job.completed_stages_json) if job.completed_stages_json else [],
        "backup_id": job.backup_id,
        "report_export_ref": job.report_export_ref,
        "summary": json.loads(job.summary_json) if job.summary_json else None,
        "error_message": job.error_message,
        "created_at": job.created_at,
        "completed_at": job.completed_at,
    }
