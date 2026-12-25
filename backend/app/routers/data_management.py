"""Admin Data Management, Graduated Batch Purge, Storage Report & Audit Logs Router.

Strictly Administrator-only (`require_admin`).
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.audit import audit
from app.auth import require_admin
from app.database import get_db
from app.models import AuditLog, Course, CourseMembership, User
from app.rate_limit import client_ip
from app.services.backup_manager import (
    apply_backup_retention,
    list_backups,
    run_isolated_restore_test,
    verify_backup_by_id,
)
from app.services.backup_scheduler import (
    get_scheduler_status,
    run_scheduled_backup_cycle,
)
from app.services.data_management import (
    archive_heavy_student_storage,
    build_storage_report,
    create_and_verify_backup,
    permanently_delete_students,
    preview_students_impact,
    verify_backup_id_for_purge,
)

router = APIRouter(prefix="/admin", tags=["Admin Data Management & Audit"])


class BatchPurgeRequest(BaseModel):
    course_id: Optional[int] = None
    academic_year: Optional[str] = None
    department: Optional[str] = None
    division: Optional[str] = None
    batch: Optional[str] = None
    mode: str = Field(..., pattern="^(delete_accounts|archive_heavy_storage)$")
    backup_id: str = Field(..., min_length=4, max_length=200)
    confirmation_phrase: str = Field(..., min_length=4, max_length=100)
    include_shared_course_students: bool = False


def _clean_opt_str(val: Optional[str]) -> Optional[str]:
    if isinstance(val, str):
        cleaned = val.strip()
        return cleaned or None
    return None


def _resolve_batch_student_ids(
    db: Session,
    *,
    course_id: Optional[int] = None,
    academic_year: Optional[str] = None,
    department: Optional[str] = None,
    division: Optional[str] = None,
    batch: Optional[str] = None,
) -> Tuple[List[int], List[int]]:
    """Return (matched_course_ids, student_ids) for the selected graduating batch."""
    cid_val = course_id if isinstance(course_id, int) else None
    ay = _clean_opt_str(academic_year)
    dept = _clean_opt_str(department)
    div = _clean_opt_str(division)
    b = _clean_opt_str(batch)

    q = db.query(Course.id)
    has_filter = False
    if cid_val is not None:
        c = db.query(Course).filter(Course.id == cid_val).first()
        if not c:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selected course/class not found.")
        q = q.filter(Course.id == cid_val)
        has_filter = True
    if ay:
        q = q.filter(Course.academic_year.ilike(f"%{ay}%"))
        has_filter = True
    if dept:
        q = q.filter(Course.department.ilike(f"%{dept}%"))
        has_filter = True
    if div:
        q = q.filter(Course.division.ilike(f"%{div}%"))
        has_filter = True
    if b:
        q = q.filter(Course.batch.ilike(f"%{b}%"))
        has_filter = True
    if not has_filter:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Select a course, academic year, department, division, or batch.",
        )
    cids = [cid for (cid,) in q.all()]

    if not cids:
        return [], []

    sids = [
        int(uid)
        for (uid,) in db.query(CourseMembership.user_id)
        .join(User, User.id == CourseMembership.user_id)
        .filter(
            CourseMembership.course_id.in_(cids),
            CourseMembership.role == "student",
            User.role == "student",
        )
        .distinct()
        .all()
    ]
    return cids, sids


# =========================================================
# STORAGE REPORT & BACKUP
# =========================================================

@router.get("/data/storage-report")
def get_storage_report(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    return build_storage_report(db)


@router.post("/data/backup")
def run_verified_backup(
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Create and verify a database backup before any irreversible purge."""
    res = create_and_verify_backup(db, actor_id=admin.id)
    audit(
        "database_backup_verified",
        ip=client_ip(request),
        actor_id=admin.id,
        actor_role=admin.role,
        db=db,
        backup_id=res["backup_id"],
        mode=res["mode"],
        size_bytes=res["size_bytes"],
        sha256=res["sha256"][:16],
    )
    db.commit()
    return res


@router.get("/data/backups")
def get_backups_list(
    _admin: User = Depends(require_admin),
):
    """List all persistent backups in BACKUP_DIR with live existence, 3-level verification, offsite & scheduler status."""
    import os
    require_restore = os.getenv("REQUIRE_RESTORE_TEST_FOR_PURGE", "false").strip().lower() in ("1", "true", "yes")
    return {
        "items": list_backups(),
        "require_restore_test_for_purge": require_restore,
        "scheduler": get_scheduler_status(),
    }


@router.get("/data/backups/scheduler/status")
def get_backup_scheduler_status(
    _admin: User = Depends(require_admin),
):
    return get_scheduler_status()


@router.post("/data/backups/scheduler/run")
def run_backup_scheduler_now(
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Admin-only trigger to execute one full scheduled backup + verify + restore-test + retention cycle."""
    return run_scheduled_backup_cycle(db, actor_id=admin.id)


@router.get("/data/backups/{backup_id}")
def get_backup_details(
    backup_id: str,
    _admin: User = Depends(require_admin),
):
    """Inspect metadata and verification status of a specific backup."""
    return verify_backup_by_id(backup_id)


@router.post("/data/backups/{backup_id}/verify")
def verify_backup_endpoint(
    backup_id: str,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Run live Level 1 (File Integrity) and Level 2 (Dump Structure) verification on a backup."""
    return verify_backup_by_id(backup_id, db=db, actor_id=admin.id, ip=client_ip(request))


@router.post("/data/backups/{backup_id}/test-restore")
def test_restore_backup_endpoint(
    backup_id: str,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Run Level 3 isolated MySQL restoration test against a temporary database (never touches live DB)."""
    return run_isolated_restore_test(db, backup_id, actor_id=admin.id, ip=client_ip(request))


@router.post("/data/backups/retention")
def run_backup_retention_endpoint(
    request: Request,
    dry_run: bool = Query(False),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Evaluate or apply configured daily/weekly/monthly backup retention safely."""
    return apply_backup_retention(db, dry_run=dry_run, actor_id=admin.id, ip=client_ip(request))


# =========================================================
# GRADUATED BATCH PREVIEW & PURGE
# =========================================================

@router.get("/data/batch-preview")
def preview_graduated_batch(
    course_id: Optional[int] = Query(None),
    academic_year: Optional[str] = Query(None),
    department: Optional[str] = Query(None),
    division: Optional[str] = Query(None),
    batch: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    cids, sids = _resolve_batch_student_ids(
        db,
        course_id=course_id,
        academic_year=academic_year,
        department=department,
        division=division,
        batch=batch,
    )
    impact = preview_students_impact(db, sids, exclude_course_id=course_id, exclude_course_ids=cids)
    courses = (
        db.query(Course).filter(Course.id.in_(cids)).all()
        if cids
        else []
    )
    return {
        "matched_courses": [
            {
                "id": c.id,
                "name": c.name,
                "academic_year": c.academic_year,
                "department": c.department,
                "division": c.division,
                "batch": c.batch,
                "status": c.status,
            }
            for c in courses
        ],
        **impact,
    }


@router.post("/data/batch-purge")
def execute_graduated_batch_purge(
    payload: BatchPurgeRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """
    Execute a backup-verified, confirmation-gated graduated batch purge:
    - mode == 'delete_accounts': requires confirmation_phrase == 'DELETE GRADUATED BATCH'
    - mode == 'archive_heavy_storage': requires confirmation_phrase == 'ARCHIVE HEAVY DATA'
    """
    expected_phrase = (
        "DELETE GRADUATED BATCH" if payload.mode == "delete_accounts" else "ARCHIVE HEAVY DATA"
    )
    if payload.confirmation_phrase.strip() != expected_phrase:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Confirmation phrase mismatch. Type exactly: {expected_phrase}",
        )

    # 1. Verify recent backup exists and passes all 6 integrity/environment gates
    backup_info = verify_backup_id_for_purge(payload.backup_id, db=db)

    # 2. Resolve target student IDs
    cids, sids = _resolve_batch_student_ids(
        db,
        course_id=payload.course_id,
        academic_year=payload.academic_year,
        department=payload.department,
        division=payload.division,
        batch=payload.batch,
    )
    if not sids:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No student accounts found in the selected batch.",
        )

    # Guard against deleting students actively enrolled in another non-legacy active course
    impact = preview_students_impact(db, sids, exclude_course_id=payload.course_id, exclude_course_ids=cids)
    target_sids = list(sids)
    skipped_shared: List[int] = []
    if payload.mode == "delete_accounts" and not payload.include_shared_course_students and impact["shared_other_course_student_ids"]:
        shared_set = set(impact["shared_other_course_student_ids"])
        skipped_shared = [s for s in target_sids if s in shared_set]
        target_sids = [s for s in target_sids if s not in shared_set]
        if not target_sids:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="All students in this batch are still actively enrolled in another course. Check 'Include students in other active courses' or remove them there first.",
            )

    pre_impact = preview_students_impact(db, target_sids, exclude_course_id=payload.course_id, exclude_course_ids=cids)
    try:
        if payload.mode == "delete_accounts":
            result = permanently_delete_students(db, target_sids)
            for c in db.query(Course).filter(Course.id.in_(cids)).all():
                c.status = "archived"
            total_removed = sum(int(v or 0) for v in result.values())
            result["total_records_removed"] = total_removed
            result["records_retained"] = len(skipped_shared)
            result["reclaimed_bytes"] = pre_impact["estimated_reclaimable_bytes"]
            result["reclaimed_mb"] = pre_impact["estimated_reclaimable_mb"]
        else:
            result = archive_heavy_student_storage(db, target_sids, course_id=payload.course_id, course_ids=cids)
            result["total_records_removed"] = int(result.get("submissions_trimmed", 0)) + int(result.get("attachments_cleared", 0))
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        audit(
            "graduated_batch_purge_failed",
            ip=client_ip(request),
            actor_id=admin.id,
            actor_role=admin.role,
            outcome="failed",
            db=db,
            mode=payload.mode,
            backup_id=backup_info["backup_id"],
            error=str(exc)[:300],
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Purge rolled back due to error: {exc}",
        )

    audit(
        "graduated_batch_purged" if payload.mode == "delete_accounts" else "graduated_batch_archived_heavy",
        ip=client_ip(request),
        actor_id=admin.id,
        actor_role=admin.role,
        target_id=payload.course_id,
        db=db,
        mode=payload.mode,
        backup_id=backup_info["backup_id"],
        course_ids=cids,
        target_student_count=len(target_sids),
        skipped_shared_count=len(skipped_shared),
        summary=result,
    )
    db.commit()

    return {
        "status": "completed",
        "mode": payload.mode,
        "backup_id": backup_info["backup_id"],
        "target_student_count": len(target_sids),
        "skipped_shared_student_ids": skipped_shared,
        "records_removed": result.get("total_records_removed", 0),
        "records_retained": result.get("records_retained", 0),
        "reclaimed_mb": result.get("reclaimed_mb", 0.0),
        "result": result,
    }


# =========================================================
# PERSISTENT AUDIT LOGS (READ-ONLY FOR ADMINS)
# =========================================================

@router.get("/audit-logs")
def list_audit_logs(
    action: Optional[str] = Query(None, max_length=80),
    actor_id: Optional[int] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    q = db.query(AuditLog)
    if action and action.strip():
        q = q.filter(AuditLog.action.ilike(f"%{action.strip()}%"))
    if actor_id is not None:
        q = q.filter(AuditLog.actor_id == actor_id)
    total = q.count()
    rows = q.order_by(desc(AuditLog.created_at), desc(AuditLog.id)).offset(skip).limit(limit).all()

    actor_ids = {r.actor_id for r in rows if r.actor_id is not None}
    actor_map = (
        {u.id: u.name for u in db.query(User.id, User.name).filter(User.id.in_(actor_ids)).all()}
        if actor_ids
        else {}
    )

    items = []
    for r in rows:
        details = None
        if r.details_json:
            try:
                details = json.loads(r.details_json)
            except Exception:
                details = r.details_json
        items.append({
            "id": r.id,
            "action": r.action,
            "actor_id": r.actor_id,
            "actor_name": actor_map.get(r.actor_id) if r.actor_id else None,
            "actor_role": r.actor_role,
            "target_id": r.target_id,
            "outcome": r.outcome,
            "ip": r.ip,
            "details": details,
            "created_at": r.created_at,
        })
    return {"total": total, "items": items}
