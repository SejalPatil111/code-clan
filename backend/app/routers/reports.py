"""Phase 4 + Advanced Academic Reporting Router (Excel, CSV, CSV-ZIP, PDF, Word)."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.audit import audit
from app.auth import require_teacher
from app.database import get_db
from app.models import User
from app.rate_limit import client_ip
from app.services.courses import get_teacher_scoped_student_ids
from app.services.report_data import (
    build_detailed_class_report_data,
    build_detailed_student_report_data,
)
from app.services.report_export import generate_export_file
from app.services.report_jobs import (
    cancel_or_delete_job,
    enqueue_report_job,
    get_job_raw,
    get_storage_dir,
    list_owner_jobs,
    serialize_job_public,
)

router = APIRouter(prefix="/teacher/reports", tags=["Teacher Report Export"])


@router.get("/export")
def export_report(
    request: Request,
    category: str = Query(..., pattern="^(student_records|class_records|student_report|class_report)$"),
    format: str = Query("xlsx", pattern="^(xlsx|csv|csv_zip|pdf|docx)$"),
    course_id: Optional[int] = Query(None),
    student_id: Optional[int] = Query(None),
    period: str = Query("monthly", pattern="^(weekly|monthly|custom)$"),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    assignment_id: Optional[int] = Query(None),
    practical_id: Optional[int] = Query(None),
    coding_test_id: Optional[int] = Query(None),
    academic_year: Optional[str] = Query(None),
    division: Optional[str] = Query(None),
    semester: Optional[str] = Query(None),
    roll_number: Optional[str] = Query(None),
    activity_type: Optional[str] = Query(None, pattern="^(coding_test|assignment|practical)$"),
    submission_status: Optional[str] = Query(None),
    include_charts: bool = Query(True),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    """
    Download advanced academic records or performance reports in Excel (.xlsx), CSV (.csv),
    multi-sheet CSV bundle (.zip via format=csv_zip), PDF (.pdf), or Word (.docx).
    Strictly teacher/admin-only, with backend course-level authorization.
    """
    allowed_sids = get_teacher_scoped_student_ids(db, current_user, course_id=course_id)

    if category in ("student_records", "student_report"):
        if student_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="student_id is required for individual student exports.",
            )
        if allowed_sids is not None and student_id not in set(allowed_sids):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to export records for this student.",
            )
        student = db.query(User).filter(User.id == student_id, User.role == "student").first()
        if not student:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student not found.")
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
        if student_id is not None and allowed_sids is not None and student_id not in set(allowed_sids):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to export records for this student.",
            )
        data = build_detailed_class_report_data(
            db,
            generated_by=current_user,
            course_id=course_id,
            student_id=student_id,
            period=period,
            start_date=start_date,
            end_date=end_date,
            assignment_id=assignment_id,
            practical_id=practical_id,
            coding_test_id=coding_test_id,
            academic_year=academic_year,
            division=division,
            semester=semester,
            roll_number=roll_number,
            activity_type=activity_type,
            submission_status=submission_status,
            allowed_student_ids=allowed_sids,
        )

    file_bytes, media_type, filename = generate_export_file(
        category=category,
        fmt=format,
        analytics_data=data,
        include_charts=include_charts,
    )

    audit(
        "report_exported",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=student_id,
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


# =========================================================
# PHASE 2: ASYNCHRONOUS REDIS-BACKED REPORT GENERATION JOBS
# =========================================================

class ReportJobCreateRequest(BaseModel):
    category: str = Field(..., pattern="^(student_records|class_records|student_report|class_report)$")
    format: str = Field("xlsx", pattern="^(xlsx|csv|csv_zip|pdf|docx)$")
    course_id: Optional[int] = None
    student_id: Optional[int] = None
    period: str = Field("monthly", pattern="^(weekly|monthly|custom)$")
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    assignment_id: Optional[int] = None
    practical_id: Optional[int] = None
    coding_test_id: Optional[int] = None
    academic_year: Optional[str] = None
    division: Optional[str] = None
    semester: Optional[str] = None
    roll_number: Optional[str] = None
    activity_type: Optional[str] = Field(None, pattern="^(coding_test|assignment|practical)$")
    submission_status: Optional[str] = None
    include_charts: bool = True


@router.post("/jobs", status_code=status.HTTP_202_ACCEPTED)
def create_report_job(
    payload: ReportJobCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    """Validate course & student authorization and enqueue an async report generation job."""
    allowed_sids = get_teacher_scoped_student_ids(db, current_user, course_id=payload.course_id)

    if payload.category in ("student_records", "student_report"):
        if payload.student_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="student_id is required for individual student exports.",
            )
        if allowed_sids is not None and payload.student_id not in set(allowed_sids):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to export records for this student.",
            )
        student = db.query(User).filter(User.id == payload.student_id, User.role == "student").first()
        if not student:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student not found.")
    elif payload.student_id is not None and allowed_sids is not None and payload.student_id not in set(allowed_sids):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to export records for this student.",
        )

    job = enqueue_report_job(
        owner_id=current_user.id,
        owner_role=current_user.role,
        params=payload.model_dump(),
    )

    audit(
        "report_job_enqueued",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=payload.student_id,
        course_id=payload.course_id,
        job_id=job["job_id"],
        category=payload.category,
        format=payload.format,
        deduplicated=bool(job.get("deduplicated", False)),
    )
    return serialize_job_public(job)


@router.get("/jobs")
def list_report_jobs(
    current_user: User = Depends(require_teacher),
):
    """List the current teacher's recent asynchronous report jobs."""
    return {"jobs": list_owner_jobs(current_user.id)}


@router.get("/jobs/{job_id}")
def get_report_job_status(
    job_id: str,
    current_user: User = Depends(require_teacher),
):
    """Poll status of an async report job. Enforces strict owner isolation."""
    job = get_job_raw(job_id)
    if not job or int(job.get("owner_id", -1)) != int(current_user.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report job not found.")
    return serialize_job_public(job)


@router.get("/jobs/{job_id}/download")
def download_report_job_file(
    job_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    """Download a completed async report after re-verifying ownership, course RBAC, and expiry."""
    job = get_job_raw(job_id)
    if not job or int(job.get("owner_id", -1)) != int(current_user.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report job not found.")

    # Re-verify course/student authorization at download time (defends against revoked membership)
    course_id = job.get("course_id")
    student_id = job.get("student_id")
    allowed_sids = get_teacher_scoped_student_ids(db, current_user, course_id=course_id)
    if student_id is not None and allowed_sids is not None and int(student_id) not in set(allowed_sids):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to download records for this student.",
        )

    st = job.get("status")
    if st == "expired":
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="This report link has expired. Please regenerate.")
    if st == "failed":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=job.get("error") or "Report generation failed.")
    if st != "completed" or not job.get("file_path"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Report is not ready yet (status: {st}).")

    fpath = Path(job["file_path"]).resolve()
    if fpath.parent != get_storage_dir() or not fpath.is_file():
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Report file has expired or been cleaned up.")

    file_bytes = fpath.read_bytes()
    filename = job.get("filename") or fpath.name
    media_type = job.get("media_type") or "application/octet-stream"

    audit(
        "report_job_downloaded",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=student_id,
        course_id=course_id,
        job_id=job_id,
        filename=filename,
    )

    return Response(
        content=file_bytes,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.delete("/jobs/{job_id}")
def delete_or_cancel_report_job(
    job_id: str,
    current_user: User = Depends(require_teacher),
):
    """Cancel a queued/processing job or delete a completed report's temporary file."""
    job = cancel_or_delete_job(job_id, current_user.id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report job not found.")
    return serialize_job_public(job)
