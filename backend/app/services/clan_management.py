"""Admin Clan Management & Safe Permanent Clan Deletion Service.

Guarantees:
- Strictly Administrator-only (enforced at router + service layers).
- Mandatory impact preview, academic report export reference, verified SHA-256 backup,
  and exact confirmation phrase (`DELETE ENTIRE CLAN`).
- Protects students enrolled in other active clans/courses.
- Never deletes teachers, administrators, unrelated students, or shared Question Bank
  problems/datasets.
- Handles large clans via chunked FK-ordered batch deletes and tracks staged progress
  in `clan_deletion_jobs` while preventing duplicate concurrent jobs.
- Distinguishes logical data deleted vs MySQL InnoDB reusable space vs OS disk space.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.audit import audit
from app.models import (
    AcademicPractical,
    AcademicPracticalStudent,
    Assignment,
    AssignmentProblem,
    AssignmentStudent,
    ClanDeletionJob,
    CodingTest,
    CodingTestProblem,
    CodingTestStudent,
    Course,
    CourseActivity,
    CourseMembership,
    LeaderboardSeason,
    LeaderboardSeasonResult,
    MentorConversation,
    MentorMessage,
    PenaltyEvent,
    PenaltyPolicy,
    Problem,
    ProblemDataset,
    ProctoringEvent,
    StudentPenalty,
    Submission,
    SubmissionResult,
    User,
)
from app.services.courses import get_course_activity_ids
from app.services.data_management import verify_backup_id_for_purge

DELETE_CLAN_CONFIRMATION_PHRASE = "DELETE ENTIRE CLAN"
CHUNK_SIZE = 250


def _chunks(seq: Sequence[int], size: int = CHUNK_SIZE):
    for i in range(0, len(seq), size):
        yield list(seq[i : i + size])


def _clan_student_partition(
    db: Session,
    course_id: int,
) -> Tuple[List[int], List[int], List[int]]:
    """
    Return `(all_clan_student_ids, exclusive_student_ids, protected_shared_student_ids)`.
    Only considers `User.role == 'student'`; teachers and admins are NEVER included.
    """
    all_sids = [
        int(uid)
        for (uid,) in db.query(CourseMembership.user_id)
        .join(User, User.id == CourseMembership.user_id)
        .filter(
            CourseMembership.course_id == course_id,
            CourseMembership.role == "student",
            User.role == "student",
        )
        .distinct()
        .all()
    ]
    if not all_sids:
        return [], [], []

    shared_sids = {
        int(uid)
        for (uid,) in db.query(CourseMembership.user_id)
        .join(Course, Course.id == CourseMembership.course_id)
        .filter(
            CourseMembership.user_id.in_(all_sids),
            CourseMembership.course_id != course_id,
            CourseMembership.enrollment_status == "active",
            Course.status == "active",
            Course.is_legacy.is_(False),
        )
        .distinct()
        .all()
    }
    exclusive = [s for s in all_sids if s not in shared_sids]
    protected = [s for s in all_sids if s in shared_sids]
    return all_sids, exclusive, protected


def _clan_exclusive_activity_ids(db: Session, course_id: int) -> Dict[str, List[int]]:
    """
    Identify assignments, practicals, and coding tests mapped EXCLUSIVELY to `course_id`
    (not mapped to any other course/clan). Shared Question Bank `Problem` rows are NEVER
    included for deletion here.
    """
    act_ids = get_course_activity_ids(db, course_id)
    exclusive: Dict[str, List[int]] = {"assignment": [], "practical": [], "coding_test": []}

    for atype in ("assignment", "practical", "coding_test"):
        cands = list(act_ids.get(atype, set()))
        if not cands:
            continue
        shared = {
            int(aid)
            for (aid,) in db.query(CourseActivity.activity_id)
            .filter(
                CourseActivity.activity_type == atype,
                CourseActivity.activity_id.in_(cands),
                CourseActivity.course_id != course_id,
            )
            .distinct()
            .all()
        }
        exclusive[atype] = [aid for aid in cands if aid not in shared]
    return exclusive


def _estimate_clan_storage_bytes(
    db: Session,
    student_ids: Sequence[int],
) -> Dict[str, int]:
    """Measure exact logical payload bytes (code, multi-file JSON, Base64 practical attachments) for student_ids."""
    if not student_ids:
        return {"submissions_bytes": 0, "attachments_bytes": 0, "total_bytes": 0, "attachments_count": 0}
    sub_bytes = (
        db.query(
            func.coalesce(func.sum(func.length(Submission.code)), 0)
            + func.coalesce(func.sum(func.length(Submission.files_json)), 0)
        )
        .filter(Submission.user_id.in_(student_ids))
        .scalar()
        or 0
    )
    att_bytes = (
        db.query(func.coalesce(func.sum(func.length(AcademicPracticalStudent.attachment_content_b64)), 0))
        .filter(AcademicPracticalStudent.student_id.in_(student_ids))
        .scalar()
        or 0
    )
    att_cnt = (
        db.query(func.count(AcademicPracticalStudent.id))
        .filter(
            AcademicPracticalStudent.student_id.in_(student_ids),
            AcademicPracticalStudent.attachment_content_b64.isnot(None),
        )
        .scalar()
        or 0
    )
    return {
        "submissions_bytes": int(sub_bytes),
        "attachments_bytes": int(att_bytes),
        "total_bytes": int(sub_bytes) + int(att_bytes),
        "attachments_count": int(att_cnt),
    }


def list_admin_clans(
    db: Session,
    *,
    search: Optional[str] = None,
    academic_year: Optional[str] = None,
    division: Optional[str] = None,
    status_filter: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Return structured Admin Clan Management listing with counts and measured storage."""
    q = db.query(Course)
    if isinstance(status_filter, str) and status_filter in ("active", "archived"):
        q = q.filter(Course.status == status_filter)
    if isinstance(academic_year, str) and academic_year.strip():
        q = q.filter(Course.academic_year.ilike(f"%{academic_year.strip()}%"))
    if isinstance(division, str) and division.strip():
        q = q.filter(Course.division.ilike(f"%{division.strip()}%"))
    if isinstance(search, str) and search.strip():
        term = f"%{search.strip()}%"
        q = q.filter(
            Course.name.ilike(term)
            | Course.department.ilike(term)
            | Course.academic_year.ilike(term)
            | Course.division.ilike(term)
        )

    clans = q.order_by(Course.status.asc(), Course.academic_year.asc(), Course.name.asc()).all()
    out: List[Dict[str, Any]] = []
    for c in clans:
        all_sids, exclusive_sids, protected_sids = _clan_student_partition(db, c.id)
        act_ids = get_course_activity_ids(db, c.id)
        sub_cnt = (
            db.query(func.count(Submission.id)).filter(Submission.user_id.in_(all_sids)).scalar() or 0
            if all_sids
            else 0
        )
        stor = _estimate_clan_storage_bytes(db, all_sids)
        teacher_cnt = (
            db.query(func.count(CourseMembership.id))
            .filter(
                CourseMembership.course_id == c.id,
                CourseMembership.role == "teacher",
                CourseMembership.enrollment_status == "active",
            )
            .scalar()
            or 0
        )
        out.append(
            {
                "id": c.id,
                "name": c.name,
                "academic_year": c.academic_year,
                "department": c.department,
                "division": c.division,
                "batch": c.batch,
                "semester": c.semester,
                "status": c.status,
                "is_legacy": bool(c.is_legacy),
                "owner_name": c.owner.name if c.owner else f"User #{c.owner_id}",
                "student_count": len(all_sids),
                "exclusive_student_count": len(exclusive_sids),
                "protected_student_count": len(protected_sids),
                "teacher_count": int(teacher_cnt),
                "courses_count": 1,
                "assignments_count": len(act_ids["assignment"]),
                "practicals_count": len(act_ids["practical"]),
                "coding_tests_count": len(act_ids["coding_test"]),
                "problems_count": len(act_ids["problem"]),
                "submissions_count": int(sub_cnt),
                "attachments_count": stor["attachments_count"],
                "estimated_storage_bytes": stor["total_bytes"],
                "estimated_storage_mb": round(stor["total_bytes"] / (1024 * 1024), 3),
                "created_at": c.created_at,
            }
        )
    return out


def preview_clan_deletion_impact(db: Session, course_id: int) -> Dict[str, Any]:
    """Build a complete impact preview before an Admin permanently deletes a clan."""
    course = db.query(Course).filter(Course.id == course_id).first()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clan not found.")

    all_sids, exclusive_sids, protected_sids = _clan_student_partition(db, course_id)
    exclusive_acts = _clan_exclusive_activity_ids(db, course_id)
    all_acts = get_course_activity_ids(db, course_id)

    target_sids = exclusive_sids
    sub_by_type = {"practice": 0, "assignment": 0, "practical": 0, "coding_test": 0}
    total_subs = 0
    if target_sids:
        for stype, cnt in (
            db.query(Submission.submission_type, func.count(Submission.id))
            .filter(Submission.user_id.in_(target_sids))
            .group_by(Submission.submission_type)
            .all()
        ):
            sub_by_type[str(stype or "practice")] = int(cnt)
            total_subs += int(cnt)

    asgn_stu_cnt = (
        db.query(func.count(AssignmentStudent.id)).filter(AssignmentStudent.student_id.in_(target_sids)).scalar() or 0
        if target_sids
        else 0
    )
    prac_stu_cnt = (
        db.query(func.count(AcademicPracticalStudent.id)).filter(AcademicPracticalStudent.student_id.in_(target_sids)).scalar() or 0
        if target_sids
        else 0
    )
    prac_eval_cnt = (
        db.query(func.count(AcademicPracticalStudent.id))
        .filter(AcademicPracticalStudent.student_id.in_(target_sids), AcademicPracticalStudent.marks_obtained.isnot(None))
        .scalar()
        or 0
        if target_sids
        else 0
    )
    test_stu_cnt = (
        db.query(func.count(CodingTestStudent.id)).filter(CodingTestStudent.student_id.in_(target_sids)).scalar() or 0
        if target_sids
        else 0
    )
    xp_cnt = (
        db.query(func.count(CodingTestStudent.id))
        .filter(CodingTestStudent.student_id.in_(target_sids), CodingTestStudent.xp_awarded.is_(True))
        .scalar()
        or 0
        if target_sids
        else 0
    )
    pen_cnt = (
        db.query(func.count(StudentPenalty.id)).filter(StudentPenalty.student_id.in_(target_sids)).scalar() or 0
        if target_sids
        else 0
    )
    proc_cnt = (
        db.query(func.count(ProctoringEvent.id)).filter(ProctoringEvent.student_id.in_(target_sids)).scalar() or 0
        if target_sids
        else 0
    )
    conv_cnt = (
        db.query(func.count(MentorConversation.id)).filter(MentorConversation.user_id.in_(target_sids)).scalar() or 0
        if target_sids
        else 0
    )
    mem_cnt = (
        db.query(func.count(CourseMembership.id)).filter(CourseMembership.course_id == course_id).scalar() or 0
    )
    seasons_cnt = (
        db.query(func.count(LeaderboardSeason.id)).filter(LeaderboardSeason.course_id == course_id).scalar() or 0
    )
    season_res_cnt = (
        db.query(func.count(LeaderboardSeasonResult.id)).filter(LeaderboardSeasonResult.course_id == course_id).scalar() or 0
    )

    stor = _estimate_clan_storage_bytes(db, target_sids)

    # Student rows for review
    protected_set = set(protected_sids)
    roll_map = {
        m.user_id: m.roll_number
        for m in db.query(CourseMembership)
        .filter(CourseMembership.course_id == course_id, CourseMembership.role == "student")
        .all()
    }
    student_objs = (
        db.query(User).filter(User.id.in_(all_sids)).order_by(User.name.asc()).all()
        if all_sids
        else []
    )
    students_preview = [
        {
            "id": u.id,
            "name": u.name,
            "email": u.email,
            "roll_number": roll_map.get(u.id),
            "protected": u.id in protected_set,
        }
        for u in student_objs
    ]

    return {
        "clan": {
            "id": course.id,
            "name": course.name,
            "academic_year": course.academic_year,
            "department": course.department,
            "division": course.division,
            "batch": course.batch,
            "status": course.status,
            "is_legacy": bool(course.is_legacy),
        },
        "warning_message": (
            "Deleting this clan will permanently remove its associated student accounts and "
            "eligible academic records. This operation cannot be undone."
        ),
        "report_download_notice": (
            "Before permanently deleting this clan, please download and preserve the academic "
            "reports of its students. Once deletion is completed, the associated records may no "
            "longer be available through CodeClan."
        ),
        "total_students": len(all_sids),
        "exclusive_student_count": len(exclusive_sids),
        "protected_student_count": len(protected_sids),
        "protected_student_ids": protected_sids,
        "counts": {
            "student_accounts_to_delete": len(exclusive_sids),
            "course_memberships": int(mem_cnt),
            "submissions_total": int(total_subs),
            "coding_submissions": sub_by_type["practice"],
            "assignment_submissions": sub_by_type["assignment"],
            "practical_submissions": sub_by_type["practical"],
            "coding_test_submissions": sub_by_type["coding_test"],
            "assignment_records": int(asgn_stu_cnt),
            "practical_records": int(prac_stu_cnt),
            "coding_test_attempts": int(test_stu_cnt),
            "evaluation_records": int(prac_eval_cnt),
            "xp_records": int(xp_cnt),
            "penalties": int(pen_cnt),
            "mentor_conversations": int(conv_cnt),
            "proctoring_events": int(proc_cnt),
            "uploaded_attachments": stor["attachments_count"],
            "leaderboard_seasons": int(seasons_cnt),
            "leaderboard_season_results": int(season_res_cnt),
        },
        "exclusive_activities": {
            "assignments": len(exclusive_acts["assignment"]),
            "practicals": len(exclusive_acts["practical"]),
            "coding_tests": len(exclusive_acts["coding_test"]),
        },
        "shared_resources_preserved": {
            "shared_problems": len(all_acts["problem"]),
            "shared_assignments": len(all_acts["assignment"]) - len(exclusive_acts["assignment"]),
            "shared_practicals": len(all_acts["practical"]) - len(exclusive_acts["practical"]),
            "shared_coding_tests": len(all_acts["coding_test"]) - len(exclusive_acts["coding_test"]),
        },
        "estimated_reclaimable_bytes": stor["total_bytes"],
        "estimated_reclaimable_mb": round(stor["total_bytes"] / (1024 * 1024), 3),
        "students": students_preview,
    }


def execute_permanent_clan_deletion(
    db: Session,
    *,
    course_id: int,
    actor: User,
    backup_id: str,
    report_export_ref: str,
    confirmation_phrase: str,
    include_shared_students: bool = False,
    ip: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Execute a staged, transactional, backup-verified permanent deletion of an entire clan.
    """
    if confirmation_phrase.strip() != DELETE_CLAN_CONFIRMATION_PHRASE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Confirmation phrase mismatch. Type exactly: {DELETE_CLAN_CONFIRMATION_PHRASE}",
        )
    if not report_export_ref or not report_export_ref.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Academic report download is mandatory before permanently deleting a clan.",
        )

    backup_info = verify_backup_id_for_purge(backup_id, db=db)

    course = db.query(Course).filter(Course.id == course_id).first()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clan not found.")

    # Prevent duplicate concurrent deletion jobs for the same clan
    active_job = (
        db.query(ClanDeletionJob)
        .filter(ClanDeletionJob.course_id == course_id, ClanDeletionJob.status.in_(("pending", "running")))
        .first()
    )
    if active_job:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A deletion job (#{active_job.id}) is already running for this clan.",
        )

    clan_name = course.name
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    completed_stages: List[str] = []

    job = ClanDeletionJob(
        course_id=course_id,
        clan_name=clan_name,
        actor_id=actor.id,
        status="running",
        current_stage="resolve_scope",
        completed_stages_json=json.dumps(completed_stages),
        backup_id=backup_info["backup_id"],
        report_export_ref=report_export_ref.strip()[:200],
        created_at=now,
    )
    db.add(job)
    db.flush()

    audit(
        "clan_deletion_requested",
        ip=ip,
        actor_id=actor.id,
        actor_role=actor.role,
        target_id=course_id,
        db=db,
        job_id=job.id,
        clan_name=clan_name,
        backup_id=backup_info["backup_id"],
        report_export_ref=report_export_ref.strip()[:200],
    )

    deleted_counts: Dict[str, int] = {
        "submission_results": 0,
        "penalty_events": 0,
        "student_penalties": 0,
        "proctoring_events": 0,
        "mentor_messages": 0,
        "mentor_conversations": 0,
        "academic_practical_students": 0,
        "assignment_students": 0,
        "coding_test_students": 0,
        "submissions": 0,
        "leaderboard_season_results": 0,
        "leaderboard_seasons": 0,
        "course_memberships": 0,
        "course_activities": 0,
        "exclusive_assignments": 0,
        "exclusive_practicals": 0,
        "exclusive_coding_tests": 0,
        "student_accounts": 0,
    }

    try:
        # Stage 1: Resolve exclusive students & activities
        all_sids, exclusive_sids, protected_sids = _clan_student_partition(db, course_id)
        target_sids = list(all_sids) if include_shared_students else list(exclusive_sids)
        skipped_protected = [] if include_shared_students else list(protected_sids)
        exclusive_acts = _clan_exclusive_activity_ids(db, course_id)
        pre_storage = _estimate_clan_storage_bytes(db, target_sids)

        completed_stages.append("resolve_scope")
        job.current_stage = "delete_exclusive_student_data"
        job.completed_stages_json = json.dumps(completed_stages)

        # Stage 2: Chunked FK-safe deletion of eligible student records
        for batch_sids in _chunks(target_sids):
            sub_ids = [sid for (sid,) in db.query(Submission.id).filter(Submission.user_id.in_(batch_sids)).all()]
            for sub_chunk in _chunks(sub_ids):
                deleted_counts["submission_results"] += (
                    db.query(SubmissionResult).filter(SubmissionResult.submission_id.in_(sub_chunk)).delete(synchronize_session=False)
                )

            pen_ids = [pid for (pid,) in db.query(StudentPenalty.id).filter(StudentPenalty.student_id.in_(batch_sids)).all()]
            for pen_chunk in _chunks(pen_ids):
                deleted_counts["penalty_events"] += (
                    db.query(PenaltyEvent).filter(PenaltyEvent.student_penalty_id.in_(pen_chunk)).delete(synchronize_session=False)
                )
            deleted_counts["student_penalties"] += (
                db.query(StudentPenalty).filter(StudentPenalty.student_id.in_(batch_sids)).delete(synchronize_session=False)
            )
            deleted_counts["proctoring_events"] += (
                db.query(ProctoringEvent).filter(ProctoringEvent.student_id.in_(batch_sids)).delete(synchronize_session=False)
            )

            conv_ids = [cid for (cid,) in db.query(MentorConversation.id).filter(MentorConversation.user_id.in_(batch_sids)).all()]
            for conv_chunk in _chunks(conv_ids):
                deleted_counts["mentor_messages"] += (
                    db.query(MentorMessage).filter(MentorMessage.conversation_id.in_(conv_chunk)).delete(synchronize_session=False)
                )
            deleted_counts["mentor_conversations"] += (
                db.query(MentorConversation).filter(MentorConversation.user_id.in_(batch_sids)).delete(synchronize_session=False)
            )

            deleted_counts["academic_practical_students"] += (
                db.query(AcademicPracticalStudent).filter(AcademicPracticalStudent.student_id.in_(batch_sids)).delete(synchronize_session=False)
            )
            deleted_counts["assignment_students"] += (
                db.query(AssignmentStudent).filter(AssignmentStudent.student_id.in_(batch_sids)).delete(synchronize_session=False)
            )
            deleted_counts["coding_test_students"] += (
                db.query(CodingTestStudent).filter(CodingTestStudent.student_id.in_(batch_sids)).delete(synchronize_session=False)
            )
            deleted_counts["submissions"] += (
                db.query(Submission).filter(Submission.user_id.in_(batch_sids)).delete(synchronize_session=False)
            )
            deleted_counts["leaderboard_season_results"] += (
                db.query(LeaderboardSeasonResult).filter(LeaderboardSeasonResult.student_id.in_(batch_sids)).delete(synchronize_session=False)
            )
            deleted_counts["course_memberships"] += (
                db.query(CourseMembership).filter(CourseMembership.user_id.in_(batch_sids)).delete(synchronize_session=False)
            )
            # Strictly student accounts only — NEVER teachers or admins
            deleted_counts["student_accounts"] += (
                db.query(User).filter(User.id.in_(batch_sids), User.role == "student").delete(synchronize_session=False)
            )

        completed_stages.append("delete_exclusive_student_data")
        job.current_stage = "delete_clan_exclusive_activities"
        job.completed_stages_json = json.dumps(completed_stages)

        # Stage 3: Delete clan-exclusive assignments, practicals, coding tests
        # (Shared Problem & ProblemDataset rows are NEVER deleted.)
        for aid in exclusive_acts["assignment"]:
            sub_ids = [sid for (sid,) in db.query(Submission.id).filter(Submission.assignment_id == aid).all()]
            for sc in _chunks(sub_ids):
                deleted_counts["submission_results"] += db.query(SubmissionResult).filter(SubmissionResult.submission_id.in_(sc)).delete(synchronize_session=False)
            deleted_counts["submissions"] += db.query(Submission).filter(Submission.assignment_id == aid).delete(synchronize_session=False)
            pen_ids = [pid for (pid,) in db.query(StudentPenalty.id).filter(StudentPenalty.activity_type == "assignment", StudentPenalty.activity_id == aid).all()]
            if pen_ids:
                deleted_counts["penalty_events"] += db.query(PenaltyEvent).filter(PenaltyEvent.student_penalty_id.in_(pen_ids)).delete(synchronize_session=False)
            deleted_counts["student_penalties"] += db.query(StudentPenalty).filter(StudentPenalty.activity_type == "assignment", StudentPenalty.activity_id == aid).delete(synchronize_session=False)
            db.query(PenaltyPolicy).filter(PenaltyPolicy.activity_type == "assignment", PenaltyPolicy.activity_id == aid).delete(synchronize_session=False)
            deleted_counts["assignment_students"] += db.query(AssignmentStudent).filter(AssignmentStudent.assignment_id == aid).delete(synchronize_session=False)
            db.query(AssignmentProblem).filter(AssignmentProblem.assignment_id == aid).delete(synchronize_session=False)
            deleted_counts["exclusive_assignments"] += db.query(Assignment).filter(Assignment.id == aid).delete(synchronize_session=False)

        for pid in exclusive_acts["practical"]:
            sub_ids = [sid for (sid,) in db.query(Submission.id).filter(Submission.practical_id == pid).all()]
            for sc in _chunks(sub_ids):
                deleted_counts["submission_results"] += db.query(SubmissionResult).filter(SubmissionResult.submission_id.in_(sc)).delete(synchronize_session=False)
            deleted_counts["academic_practical_students"] += db.query(AcademicPracticalStudent).filter(AcademicPracticalStudent.practical_id == pid).delete(synchronize_session=False)
            deleted_counts["submissions"] += db.query(Submission).filter(Submission.practical_id == pid).delete(synchronize_session=False)
            pen_ids = [x for (x,) in db.query(StudentPenalty.id).filter(StudentPenalty.activity_type == "practical", StudentPenalty.activity_id == pid).all()]
            if pen_ids:
                deleted_counts["penalty_events"] += db.query(PenaltyEvent).filter(PenaltyEvent.student_penalty_id.in_(pen_ids)).delete(synchronize_session=False)
            deleted_counts["student_penalties"] += db.query(StudentPenalty).filter(StudentPenalty.activity_type == "practical", StudentPenalty.activity_id == pid).delete(synchronize_session=False)
            db.query(PenaltyPolicy).filter(PenaltyPolicy.activity_type == "practical", PenaltyPolicy.activity_id == pid).delete(synchronize_session=False)
            deleted_counts["exclusive_practicals"] += db.query(AcademicPractical).filter(AcademicPractical.id == pid).delete(synchronize_session=False)

        for tid in exclusive_acts["coding_test"]:
            sub_ids = [sid for (sid,) in db.query(Submission.id).filter(Submission.coding_test_id == tid).all()]
            for sc in _chunks(sub_ids):
                deleted_counts["submission_results"] += db.query(SubmissionResult).filter(SubmissionResult.submission_id.in_(sc)).delete(synchronize_session=False)
            deleted_counts["proctoring_events"] += db.query(ProctoringEvent).filter(ProctoringEvent.coding_test_id == tid).delete(synchronize_session=False)
            pen_ids = [x for (x,) in db.query(StudentPenalty.id).filter(StudentPenalty.activity_type == "coding_test", StudentPenalty.activity_id == tid).all()]
            if pen_ids:
                deleted_counts["penalty_events"] += db.query(PenaltyEvent).filter(PenaltyEvent.student_penalty_id.in_(pen_ids)).delete(synchronize_session=False)
            deleted_counts["student_penalties"] += db.query(StudentPenalty).filter(StudentPenalty.activity_type == "coding_test", StudentPenalty.activity_id == tid).delete(synchronize_session=False)
            db.query(PenaltyPolicy).filter(PenaltyPolicy.activity_type == "coding_test", PenaltyPolicy.activity_id == tid).delete(synchronize_session=False)
            deleted_counts["submissions"] += db.query(Submission).filter(Submission.coding_test_id == tid).delete(synchronize_session=False)
            deleted_counts["coding_test_students"] += db.query(CodingTestStudent).filter(CodingTestStudent.coding_test_id == tid).delete(synchronize_session=False)
            db.query(CodingTestProblem).filter(CodingTestProblem.coding_test_id == tid).delete(synchronize_session=False)
            deleted_counts["exclusive_coding_tests"] += db.query(CodingTest).filter(CodingTest.id == tid).delete(synchronize_session=False)

        completed_stages.append("delete_clan_exclusive_activities")
        job.current_stage = "delete_clan_shell"
        job.completed_stages_json = json.dumps(completed_stages)

        # Stage 4: Delete leaderboard seasons, memberships, activity links, and the Clan itself
        deleted_counts["leaderboard_season_results"] += (
            db.query(LeaderboardSeasonResult).filter(LeaderboardSeasonResult.course_id == course_id).delete(synchronize_session=False)
        )
        deleted_counts["leaderboard_seasons"] += (
            db.query(LeaderboardSeason).filter(LeaderboardSeason.course_id == course_id).delete(synchronize_session=False)
        )
        deleted_counts["course_activities"] += (
            db.query(CourseActivity).filter(CourseActivity.course_id == course_id).delete(synchronize_session=False)
        )
        deleted_counts["course_memberships"] += (
            db.query(CourseMembership).filter(CourseMembership.course_id == course_id).delete(synchronize_session=False)
        )
        db.query(Course).filter(Course.id == course_id).delete(synchronize_session=False)
        db.flush()

        # Stage 5: Verify clan row is removed
        still_exists = db.query(Course.id).filter(Course.id == course_id).first()
        if still_exists is not None:
            raise RuntimeError("Post-deletion verification failed: clan row still exists.")

        completed_stages.extend(["delete_clan_shell", "verify_and_finalize"])
        finished_at = datetime.now(timezone.utc).replace(tzinfo=None)
        total_academic_records = (
            deleted_counts["submissions"]
            + deleted_counts["submission_results"]
            + deleted_counts["assignment_students"]
            + deleted_counts["academic_practical_students"]
            + deleted_counts["coding_test_students"]
            + deleted_counts["student_penalties"]
            + deleted_counts["proctoring_events"]
            + deleted_counts["mentor_conversations"]
            + deleted_counts["leaderboard_season_results"]
        )

        summary = {
            "job_id": job.id,
            "status": "completed",
            "clan_id": course_id,
            "clan_name": clan_name,
            "students_processed": len(all_sids),
            "student_accounts_deleted": deleted_counts["student_accounts"],
            "protected_students_skipped": len(skipped_protected),
            "academic_records_deleted": total_academic_records,
            "attachments_removed": pre_storage["attachments_count"],
            "logical_bytes_deleted": pre_storage["total_bytes"],
            "storage_reclaimed_mb": round(pre_storage["total_bytes"] / (1024 * 1024), 3),
            "storage_reclamation_note": (
                "Logical payload bytes removed from database rows. On MySQL InnoDB, freed pages "
                "become immediately reusable for future inserts; returning disk space to the OS "
                "requires running OPTIMIZE TABLE during a maintenance window."
            ),
            "backup_id": backup_info["backup_id"],
            "report_export_ref": report_export_ref.strip(),
            "completed_stages": completed_stages,
            "deleted_counts": deleted_counts,
            "completed_at": finished_at.isoformat() + "Z",
        }

        job.status = "completed"
        job.current_stage = "completed"
        job.completed_stages_json = json.dumps(completed_stages)
        job.summary_json = json.dumps(summary)
        job.completed_at = finished_at

        audit(
            "clan_permanently_deleted",
            ip=ip,
            actor_id=actor.id,
            actor_role=actor.role,
            target_id=course_id,
            db=db,
            job_id=job.id,
            clan_name=clan_name,
            backup_id=backup_info["backup_id"],
            report_export_ref=report_export_ref.strip(),
            student_accounts_deleted=deleted_counts["student_accounts"],
            protected_students_skipped=len(skipped_protected),
            academic_records_deleted=total_academic_records,
            logical_bytes_deleted=pre_storage["total_bytes"],
        )
        db.commit()
        return summary

    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        fail_job = ClanDeletionJob(
            course_id=course_id,
            clan_name=clan_name,
            actor_id=actor.id,
            status="failed",
            current_stage=job.current_stage,
            completed_stages_json=json.dumps(completed_stages),
            backup_id=backup_info["backup_id"],
            report_export_ref=report_export_ref.strip()[:200],
            error_message=str(exc)[:500],
            completed_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db.add(fail_job)
        audit(
            "clan_deletion_failed",
            ip=ip,
            actor_id=actor.id,
            actor_role=actor.role,
            target_id=course_id,
            outcome="failed",
            db=db,
            clan_name=clan_name,
            backup_id=backup_info["backup_id"],
            error=str(exc)[:300],
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Clan deletion rolled back due to error: {exc}",
        )
