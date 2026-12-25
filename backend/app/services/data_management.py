"""Data Management, Safe Student Deletion, Graduated Batch Purge, Backup Verification & Storage Reporting.

Enforces strict FK dependency ordering, transactional rollback on failure,
verified pre-purge backups, and zero accidental deletion of teachers, admins,
unrelated students, or shared Question Bank content.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from fastapi import HTTPException, status
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.models import (
    AcademicPractical,
    AcademicPracticalStudent,
    Assignment,
    AssignmentStudent,
    AuditLog,
    CodingTest,
    CodingTestStudent,
    Course,
    CourseMembership,
    MentorConversation,
    MentorMessage,
    PenaltyEvent,
    Problem,
    ProblemDataset,
    ProctoringEvent,
    StudentPenalty,
    Submission,
    SubmissionResult,
    User,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def _backup_dir() -> Path:
    d = Path(os.getenv("BACKUP_DIR") or (REPO_ROOT / "backups")).expanduser()
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except OSError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Backup directory '{d}' is not writable: {exc}",
        )
    return d


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# =========================================================
# 1. DATABASE STORAGE REPORT
# =========================================================

def build_storage_report(db: Session) -> Dict[str, Any]:
    """
    Measure actual database storage usage:
    - On MySQL: queries `information_schema.TABLES` for exact data + index sizes per table.
    - On SQLite: computes actual row counts and payload byte sizes across heavy columns.
    """
    dialect = db.bind.dialect.name if db.bind is not None else "sqlite"

    total_students = db.query(func.count(User.id)).filter(User.role == "student").scalar() or 0
    active_students = db.query(func.count(User.id)).filter(User.role == "student", User.is_active.is_(True)).scalar() or 0
    deactivated_students = total_students - active_students
    total_submissions = db.query(func.count(Submission.id)).scalar() or 0

    # Measure heavy payload columns directly
    sub_code_bytes = db.query(func.coalesce(func.sum(func.length(Submission.code)), 0)).scalar() or 0
    sub_files_bytes = db.query(func.coalesce(func.sum(func.length(Submission.files_json)), 0)).scalar() or 0
    prac_att_count = (
        db.query(func.count(AcademicPracticalStudent.id))
        .filter(AcademicPracticalStudent.attachment_content_b64.isnot(None))
        .scalar()
        or 0
    )
    prac_att_bytes = (
        db.query(func.coalesce(func.sum(func.length(AcademicPracticalStudent.attachment_content_b64)), 0)).scalar()
        or 0
    )
    dataset_count = db.query(func.count(ProblemDataset.id)).scalar() or 0
    dataset_bytes = (
        db.query(func.coalesce(func.sum(func.length(ProblemDataset.content_b64)), 0)).scalar()
        or 0
    )
    mentor_msg_count = db.query(func.count(MentorMessage.id)).scalar() or 0
    mentor_msg_bytes = (
        db.query(func.coalesce(func.sum(func.length(MentorMessage.content)), 0)).scalar()
        or 0
    )

    tables_breakdown: List[Dict[str, Any]] = []
    total_db_bytes = 0
    is_exact_db_size = False

    if dialect == "mysql":
        try:
            rows = db.execute(
                text(
                    "SELECT TABLE_NAME, TABLE_ROWS, COALESCE(DATA_LENGTH, 0), COALESCE(INDEX_LENGTH, 0) "
                    "FROM information_schema.TABLES "
                    "WHERE TABLE_SCHEMA = DATABASE() "
                    "ORDER BY (COALESCE(DATA_LENGTH, 0) + COALESCE(INDEX_LENGTH, 0)) DESC"
                )
            ).fetchall()
            for tname, trows, dlen, ilen in rows:
                sz = int(dlen or 0) + int(ilen or 0)
                total_db_bytes += sz
                tables_breakdown.append({
                    "table": str(tname),
                    "rows": int(trows or 0),
                    "size_bytes": sz,
                    "size_mb": round(sz / (1024 * 1024), 3),
                    "data_mb": round(int(dlen or 0) / (1024 * 1024), 3),
                    "index_mb": round(int(ilen or 0) / (1024 * 1024), 3),
                    "total_mb": round(sz / (1024 * 1024), 3),
                })
            is_exact_db_size = True
        except Exception:
            pass

    if not tables_breakdown:
        for tname, model in (
            ("submissions", Submission),
            ("submission_results", SubmissionResult),
            ("academic_practical_students", AcademicPracticalStudent),
            ("problem_datasets", ProblemDataset),
            ("assignment_students", AssignmentStudent),
            ("coding_test_students", CodingTestStudent),
            ("course_memberships", CourseMembership),
            ("users", User),
            ("audit_logs", AuditLog),
        ):
            cnt = db.query(func.count(model.id)).scalar() or 0
            est = int(sub_code_bytes + sub_files_bytes) if tname == "submissions" else (
                int(prac_att_bytes) if tname == "academic_practical_students" else (
                    int(dataset_bytes) if tname == "problem_datasets" else cnt * 256
                )
            )
            total_db_bytes += est
            tables_breakdown.append({
                "table": tname,
                "rows": cnt,
                "size_bytes": est,
                "size_mb": round(est / (1024 * 1024), 3),
                "data_mb": round(est / (1024 * 1024), 3),
                "index_mb": 0.0,
                "total_mb": round(est / (1024 * 1024), 3),
            })

    reclaimable_heavy_bytes = int(sub_code_bytes) + int(sub_files_bytes) + int(prac_att_bytes)
    other_large_payload_bytes = int(dataset_bytes) + int(mentor_msg_bytes)
    total_courses = db.query(func.count(Course.id)).scalar() or 0
    total_audit_logs = db.query(func.count(AuditLog.id)).scalar() or 0

    return {
        "dialect": dialect,
        "measurement_mode": "exact_mysql_information_schema" if is_exact_db_size else "estimated_payload_bytes",
        "note": "Exact MySQL information_schema sizes" if is_exact_db_size else "Estimated from payload byte lengths",
        "total_db_bytes": int(total_db_bytes),
        "total_db_mb": round(total_db_bytes / (1024 * 1024), 2),
        "total_students": int(total_students),
        "active_students": int(active_students),
        "deactivated_students": int(deactivated_students),
        "total_submissions": int(total_submissions),
        "counts": {
            "students": int(total_students),
            "active_students": int(active_students),
            "deactivated_students": int(deactivated_students),
            "submissions": int(total_submissions),
            "courses": int(total_courses),
            "audit_logs": int(total_audit_logs),
            "problem_datasets": int(dataset_count),
            "mentor_messages": int(mentor_msg_count),
        },
        "heavy_payloads": {
            "submissions_code_mb": round(int(sub_code_bytes) / (1024 * 1024), 3),
            "submissions_files_mb": round(int(sub_files_bytes) / (1024 * 1024), 3),
            "submissions_total_mb": round((int(sub_code_bytes) + int(sub_files_bytes)) / (1024 * 1024), 3),
            "practical_attachments_count": int(prac_att_count),
            "practical_attachments_mb": round(int(prac_att_bytes) / (1024 * 1024), 3),
            "problem_datasets_count": int(dataset_count),
            "problem_datasets_mb": round(int(dataset_bytes) / (1024 * 1024), 3),
            "mentor_messages_count": int(mentor_msg_count),
            "mentor_messages_mb": round(int(mentor_msg_bytes) / (1024 * 1024), 3),
            "other_large_payloads_mb": round(other_large_payload_bytes / (1024 * 1024), 3),
            "estimated_reclaimable_mb": round(reclaimable_heavy_bytes / (1024 * 1024), 3),
        },
        "submissions_code_bytes": int(sub_code_bytes),
        "submissions_files_bytes": int(sub_files_bytes),
        "practical_attachments_count": int(prac_att_count),
        "practical_attachments_bytes": int(prac_att_bytes),
        "practical_attachments_mb": round(prac_att_bytes / (1024 * 1024), 3),
        "problem_datasets_count": int(dataset_count),
        "problem_datasets_bytes": int(dataset_bytes),
        "mentor_messages_count": int(mentor_msg_count),
        "mentor_messages_bytes": int(mentor_msg_bytes),
        "estimated_reclaimable_heavy_bytes": reclaimable_heavy_bytes,
        "estimated_reclaimable_heavy_mb": round(reclaimable_heavy_bytes / (1024 * 1024), 3),
        "tables": tables_breakdown[:20],
        "storage_reclamation_model": {
            "logical_data_deleted": "Measured exact payload bytes removed from submissions, files_json, and Base64 attachments.",
            "mysql_reusable_space": "On MySQL InnoDB, deleted row pages are immediately marked reusable internally for new writes.",
            "os_disk_space_returned": "Returning freed InnoDB tablespace back to the OS requires running OPTIMIZE TABLE during a maintenance window.",
            "base64_attachment_note": (
                f"{int(prac_att_count)} practical attachment(s) ({round(prac_att_bytes / (1024 * 1024), 3)} MB) are stored as Base64 in MySQL MEDIUMTEXT "
                "(~33% overhead over raw binary). Moving large uploads to filesystem/S3 object storage is recommended for >1000 students/year."
            ),
        },
        "recommendations": [
            "Use 'Archive Heavy Storage' on graduated batches to clear Base64 practical attachments and old code payloads while retaining marks and summaries.",
            "Use Admin 'Clan Management' to permanently delete graduated clans after downloading academic reports and verifying backups.",
            "For long-term scaling (>1000 students/year), consider moving practical attachments (>1 MB) to external filesystem/S3 object storage instead of MySQL MEDIUMTEXT.",
        ],
    }


# =========================================================
# 2. BACKUP CREATION & VERIFICATION (delegates to backup_manager)
# =========================================================

def create_and_verify_backup(db: Session, *, actor_id: int) -> Dict[str, Any]:
    from app.services.backup_manager import create_and_verify_backup_v2
    return create_and_verify_backup_v2(db, actor_id=actor_id)


def verify_backup_id_for_purge(
    backup_id: str,
    *,
    db: Optional[Session] = None,
    max_age_minutes: int = 120,
) -> Dict[str, Any]:
    from app.services.backup_manager import verify_backup_for_purge_v2
    return verify_backup_for_purge_v2(backup_id, db=db, max_age_minutes=max_age_minutes)


# =========================================================
# 3. STUDENT DELETION PREVIEW & TRANSACTIONAL CASCADE DELETE
# =========================================================

def preview_students_impact(
    db: Session,
    student_ids: Sequence[int],
    *,
    exclude_course_id: Optional[int] = None,
    exclude_course_ids: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """Inspect all dependent records and reclaimable storage for a set of student IDs."""
    sids = sorted({int(s) for s in student_ids if s is not None})
    if not sids:
        return {
            "total_students": 0,
            "student_count": 0,
            "eligible_delete_count": 0,
            "protected_shared_count": 0,
            "students": [],
            "counts": {},
            "dependent_counts": {},
            "estimated_reclaimable_bytes": 0,
            "estimated_reclaimable_mb": 0.0,
            "shared_other_course_student_ids": [],
        }

    students = db.query(User).filter(User.id.in_(sids), User.role == "student").order_by(User.name.asc()).all()
    valid_sids = [u.id for u in students]
    if not valid_sids:
        return {
            "total_students": 0,
            "student_count": 0,
            "eligible_delete_count": 0,
            "protected_shared_count": 0,
            "students": [],
            "counts": {},
            "dependent_counts": {},
            "estimated_reclaimable_bytes": 0,
            "estimated_reclaimable_mb": 0.0,
            "shared_other_course_student_ids": [],
        }

    sub_ids = [sid for (sid,) in db.query(Submission.id).filter(Submission.user_id.in_(valid_sids)).all()]
    sub_res_cnt = db.query(func.count(SubmissionResult.id)).filter(SubmissionResult.submission_id.in_(sub_ids)).scalar() if sub_ids else 0
    asgn_cnt = db.query(func.count(AssignmentStudent.id)).filter(AssignmentStudent.student_id.in_(valid_sids)).scalar() or 0
    prac_cnt = db.query(func.count(AcademicPracticalStudent.id)).filter(AcademicPracticalStudent.student_id.in_(valid_sids)).scalar() or 0
    test_cnt = db.query(func.count(CodingTestStudent.id)).filter(CodingTestStudent.student_id.in_(valid_sids)).scalar() or 0
    proc_cnt = db.query(func.count(ProctoringEvent.id)).filter(ProctoringEvent.student_id.in_(valid_sids)).scalar() or 0
    pen_cnt = db.query(func.count(StudentPenalty.id)).filter(StudentPenalty.student_id.in_(valid_sids)).scalar() or 0
    conv_cnt = db.query(func.count(MentorConversation.id)).filter(MentorConversation.user_id.in_(valid_sids)).scalar() or 0
    mem_cnt = db.query(func.count(CourseMembership.id)).filter(CourseMembership.user_id.in_(valid_sids)).scalar() or 0

    sub_bytes = (
        db.query(
            func.coalesce(func.sum(func.length(Submission.code)), 0)
            + func.coalesce(func.sum(func.length(Submission.files_json)), 0)
        )
        .filter(Submission.user_id.in_(valid_sids))
        .scalar()
        or 0
    )
    att_bytes = (
        db.query(func.coalesce(func.sum(func.length(AcademicPracticalStudent.attachment_content_b64)), 0))
        .filter(AcademicPracticalStudent.student_id.in_(valid_sids))
        .scalar()
        or 0
    )
    att_cnt = (
        db.query(func.count(AcademicPracticalStudent.id))
        .filter(
            AcademicPracticalStudent.student_id.in_(valid_sids),
            AcademicPracticalStudent.attachment_content_b64.isnot(None),
        )
        .scalar()
        or 0
    )

    # Compute per-student XP (awarded test XP minus unexcused penalty deductions)
    xp_awarded_rows = (
        db.query(CodingTestStudent.student_id, func.coalesce(func.sum(CodingTestStudent.xp_awarded_amount), 0))
        .filter(CodingTestStudent.student_id.in_(valid_sids), CodingTestStudent.xp_awarded.is_(True))
        .group_by(CodingTestStudent.student_id)
        .all()
    )
    xp_deduct_rows = (
        db.query(StudentPenalty.student_id, func.coalesce(func.sum(StudentPenalty.xp_deduction), 0))
        .filter(StudentPenalty.student_id.in_(valid_sids), StudentPenalty.excused.is_(False))
        .group_by(StudentPenalty.student_id)
        .all()
    )
    xp_map = {int(uid): int(amt or 0) for uid, amt in xp_awarded_rows}
    for uid, ded in xp_deduct_rows:
        xp_map[int(uid)] = max(0, xp_map.get(int(uid), 0) - int(ded or 0))

    excluded_set = set()
    if exclude_course_id is not None:
        excluded_set.add(int(exclude_course_id))
    if exclude_course_ids:
        excluded_set.update(int(cid) for cid in exclude_course_ids if cid is not None)

    shared_other: List[int] = []
    if excluded_set:
        other_rows = (
            db.query(CourseMembership.user_id)
            .join(Course, Course.id == CourseMembership.course_id)
            .filter(
                CourseMembership.user_id.in_(valid_sids),
                CourseMembership.course_id.notin_(list(excluded_set)),
                CourseMembership.enrollment_status == "active",
                Course.status == "active",
                Course.is_legacy.is_(False),
            )
            .distinct()
            .all()
        )
        shared_other = [int(uid) for (uid,) in other_rows]

    from app.services.roll_numbers import get_student_roll_map
    preferred_cid = exclude_course_id if exclude_course_id is not None else (
        next(iter(excluded_set)) if len(excluded_set) == 1 else None
    )
    rmap = get_student_roll_map(db, valid_sids, course_id=preferred_cid)

    reclaimable = int(sub_bytes) + int(att_bytes)
    dep_counts = {
        "submissions": len(sub_ids),
        "submission_results": int(sub_res_cnt or 0),
        "assignment_records": int(asgn_cnt),
        "assignment_students": int(asgn_cnt),
        "practical_records": int(prac_cnt),
        "academic_practical_students": int(prac_cnt),
        "practical_attachments": int(att_cnt),
        "coding_test_records": int(test_cnt),
        "coding_test_students": int(test_cnt),
        "proctoring_events": int(proc_cnt),
        "penalties": int(pen_cnt),
        "mentor_conversations": int(conv_cnt),
        "course_memberships": int(mem_cnt),
    }

    return {
        "total_students": len(students),
        "student_count": len(students),
        "eligible_delete_count": len(students) - len(shared_other),
        "protected_shared_count": len(shared_other),
        "students": [
            {
                "id": u.id,
                "name": u.name,
                "email": u.email,
                "xp": xp_map.get(u.id, 0),
                "is_active": u.is_active is not False,
                "roll_number": rmap.get(u.id, {}).get("roll_number"),
                "course_name": rmap.get(u.id, {}).get("course_name"),
                "academic_year": rmap.get(u.id, {}).get("academic_year"),
                "division": rmap.get(u.id, {}).get("division"),
            }
            for u in students
        ],
        "counts": dep_counts,
        "dependent_counts": dep_counts,
        "estimated_reclaimable_bytes": reclaimable,
        "estimated_reclaimable_mb": round(reclaimable / (1024 * 1024), 3),
        "shared_other_course_student_ids": shared_other,
    }


def permanently_delete_students(db: Session, student_ids: Sequence[int]) -> Dict[str, int]:
    """
    Transactionally delete ONLY `role == 'student'` users and all their dependent rows
    in strict foreign-key dependency order. Never deletes teachers, admins, or shared problems.
    Caller controls commit/rollback (or relies on automatic rollback on exception).
    """
    sids = sorted({int(s) for s in student_ids if s is not None})
    if not sids:
        return {"deleted_users": 0}

    # Strictly filter to student accounts only — NEVER allow deleting teachers or admins!
    valid_sids = [
        uid
        for (uid,) in db.query(User.id)
        .filter(User.id.in_(sids), User.role == "student")
        .all()
    ]
    if not valid_sids:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No matching student accounts found to delete.")

    deleted: Dict[str, int] = {}

    # 1. SubmissionResult (child of Submission)
    sub_ids = [sid for (sid,) in db.query(Submission.id).filter(Submission.user_id.in_(valid_sids)).all()]
    if sub_ids:
        deleted["submission_results"] = (
            db.query(SubmissionResult).filter(SubmissionResult.submission_id.in_(sub_ids)).delete(synchronize_session=False)
        )
    else:
        deleted["submission_results"] = 0

    # 2. PenaltyEvent -> StudentPenalty
    pen_ids = [pid for (pid,) in db.query(StudentPenalty.id).filter(StudentPenalty.student_id.in_(valid_sids)).all()]
    if pen_ids:
        deleted["penalty_events"] = (
            db.query(PenaltyEvent).filter(PenaltyEvent.student_penalty_id.in_(pen_ids)).delete(synchronize_session=False)
        )
    else:
        deleted["penalty_events"] = 0
    deleted["student_penalties"] = (
        db.query(StudentPenalty).filter(StudentPenalty.student_id.in_(valid_sids)).delete(synchronize_session=False)
    )

    # 3. ProctoringEvent (child of CodingTestStudent & User)
    deleted["proctoring_events"] = (
        db.query(ProctoringEvent).filter(ProctoringEvent.student_id.in_(valid_sids)).delete(synchronize_session=False)
    )

    # 4. MentorMessage -> MentorConversation
    conv_ids = [cid for (cid,) in db.query(MentorConversation.id).filter(MentorConversation.user_id.in_(valid_sids)).all()]
    if conv_ids:
        deleted["mentor_messages"] = (
            db.query(MentorMessage).filter(MentorMessage.conversation_id.in_(conv_ids)).delete(synchronize_session=False)
        )
    else:
        deleted["mentor_messages"] = 0
    deleted["mentor_conversations"] = (
        db.query(MentorConversation).filter(MentorConversation.user_id.in_(valid_sids)).delete(synchronize_session=False)
    )

    # 5. AcademicPracticalStudent (references Submission.id, so delete BEFORE Submission!)
    deleted["academic_practical_students"] = (
        db.query(AcademicPracticalStudent).filter(AcademicPracticalStudent.student_id.in_(valid_sids)).delete(synchronize_session=False)
    )

    # 6. AssignmentStudent
    deleted["assignment_students"] = (
        db.query(AssignmentStudent).filter(AssignmentStudent.student_id.in_(valid_sids)).delete(synchronize_session=False)
    )

    # 7. CodingTestStudent
    deleted["coding_test_students"] = (
        db.query(CodingTestStudent).filter(CodingTestStudent.student_id.in_(valid_sids)).delete(synchronize_session=False)
    )

    # 8. Submissions
    deleted["submissions"] = (
        db.query(Submission).filter(Submission.user_id.in_(valid_sids)).delete(synchronize_session=False)
    )

    # 9. CourseMembership
    deleted["course_memberships"] = (
        db.query(CourseMembership).filter(CourseMembership.user_id.in_(valid_sids)).delete(synchronize_session=False)
    )

    # 10. Users (strictly students)
    deleted["users"] = (
        db.query(User).filter(User.id.in_(valid_sids), User.role == "student").delete(synchronize_session=False)
    )

    db.flush()
    return deleted


def archive_heavy_student_storage(
    db: Session,
    student_ids: Sequence[int],
    *,
    course_id: Optional[int] = None,
    course_ids: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """
    Option 2: Preserve student accounts, marks, scores, XP, and academic summaries,
    while stripping heavy payload columns (old source code, multi-file JSON, practical Base64 attachments).
    Measures actual payload bytes before and after so reclaimed storage is accurate.
    """
    sids = sorted({int(s) for s in student_ids if s is not None})
    if not sids:
        return {
            "students_affected": 0,
            "submissions_trimmed": 0,
            "attachments_cleared": 0,
            "course_archived": 0,
            "records_retained": 0,
            "reclaimed_bytes": 0,
            "reclaimed_mb": 0.0,
        }

    valid_sids = [
        uid for (uid,) in db.query(User.id).filter(User.id.in_(sids), User.role == "student").all()
    ]
    if not valid_sids:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No matching student accounts found.")

    before_sub_bytes = (
        db.query(
            func.coalesce(func.sum(func.length(Submission.code)), 0)
            + func.coalesce(func.sum(func.length(Submission.files_json)), 0)
        )
        .filter(Submission.user_id.in_(valid_sids))
        .scalar()
        or 0
    )
    before_att_bytes = (
        db.query(func.coalesce(func.sum(func.length(AcademicPracticalStudent.attachment_content_b64)), 0))
        .filter(AcademicPracticalStudent.student_id.in_(valid_sids))
        .scalar()
        or 0
    )

    placeholder = "[Archived — marks & evaluation preserved]"
    subs_updated = (
        db.query(Submission)
        .filter(Submission.user_id.in_(valid_sids))
        .update(
            {Submission.code: placeholder, Submission.files_json: None},
            synchronize_session=False,
        )
    )
    atts_cleared = (
        db.query(AcademicPracticalStudent)
        .filter(
            AcademicPracticalStudent.student_id.in_(valid_sids),
            AcademicPracticalStudent.attachment_content_b64.isnot(None),
        )
        .update(
            {AcademicPracticalStudent.attachment_content_b64: None},
            synchronize_session=False,
        )
    )

    target_cids = set()
    if course_id is not None:
        target_cids.add(int(course_id))
    if course_ids:
        target_cids.update(int(cid) for cid in course_ids if cid is not None)

    course_archived = 0
    if target_cids:
        for c in db.query(Course).filter(Course.id.in_(list(target_cids))).all():
            if c.status != "archived":
                c.status = "archived"
                course_archived += 1

    db.flush()

    after_sub_bytes = (
        db.query(
            func.coalesce(func.sum(func.length(Submission.code)), 0)
            + func.coalesce(func.sum(func.length(Submission.files_json)), 0)
        )
        .filter(Submission.user_id.in_(valid_sids))
        .scalar()
        or 0
    )
    after_att_bytes = (
        db.query(func.coalesce(func.sum(func.length(AcademicPracticalStudent.attachment_content_b64)), 0))
        .filter(AcademicPracticalStudent.student_id.in_(valid_sids))
        .scalar()
        or 0
    )

    reclaimed_bytes = max(0, (int(before_sub_bytes) + int(before_att_bytes)) - (int(after_sub_bytes) + int(after_att_bytes)))
    preserved_subs = db.query(func.count(Submission.id)).filter(Submission.user_id.in_(valid_sids)).scalar() or 0
    preserved_pracs = db.query(func.count(AcademicPracticalStudent.id)).filter(AcademicPracticalStudent.student_id.in_(valid_sids)).scalar() or 0
    preserved_asgns = db.query(func.count(AssignmentStudent.id)).filter(AssignmentStudent.student_id.in_(valid_sids)).scalar() or 0
    preserved_tests = db.query(func.count(CodingTestStudent.id)).filter(CodingTestStudent.student_id.in_(valid_sids)).scalar() or 0
    records_retained = int(len(valid_sids) + preserved_subs + preserved_pracs + preserved_asgns + preserved_tests)

    return {
        "students_affected": len(valid_sids),
        "submissions_trimmed": int(subs_updated or 0),
        "attachments_cleared": int(atts_cleared or 0),
        "course_archived": course_archived,
        "records_retained": records_retained,
        "reclaimed_bytes": reclaimed_bytes,
        "reclaimed_mb": round(reclaimed_bytes / (1024 * 1024), 3),
    }
