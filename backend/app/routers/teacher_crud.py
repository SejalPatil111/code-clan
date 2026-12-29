"""Phase 2: Teacher/Admin Edit & Soft-Delete (Archive) CRUD for Problems, Assignments,
Coding Tests, and Academic Practicals.

Every destructive operation uses soft-delete (`archived_at`) so historical student submissions,
grades, XP awards, and evaluation records are NEVER lost or cascade-deleted.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.audit import audit
from app.auth import require_teacher
from app.database import get_db
from app.grading.environments import get_environment
from app.grading.evaluators import SUPPORTED_EVALUATION_TYPES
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
    PenaltyEvent,
    PenaltyPolicy,
    Problem,
    ProblemDataset,
    ProctoringEvent,
    StudentPenalty,
    Submission,
    SubmissionResult,
    TestCase,
    User,
)
from app.rate_limit import client_ip
from app.services.courses import get_teacher_course_role
from app.services.penalties import sync_activity_penalties, upsert_policy
from app.schemas import (
    AcademicPracticalResponse,
    AdditionalTestCaseInput,
    AssignmentResponse,
    CodingTestResponse,
    MAX_ADDITIONAL_TEST_CASES,
    MAX_TOTAL_TEST_CASES,
    ProblemResponse,
    TestCaseUpdateItem,
)

router = APIRouter(tags=["Teacher CRUD"])


# =========================================================
# UPDATE SCHEMAS (all fields optional for PUT/PATCH)
# =========================================================

class ProblemUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=3, max_length=200)
    description: Optional[str] = Field(None, min_length=1)
    difficulty: Optional[str] = Field(None, pattern="^(Easy|Medium|Hard)$")
    topic: Optional[str] = Field(None, min_length=1, max_length=100)
    input_format: Optional[str] = None
    output_format: Optional[str] = None
    constraints: Optional[str] = None
    examples: Optional[str] = None
    environment_id: Optional[str] = Field(None, max_length=40)
    problem_type: Optional[str] = Field(None, max_length=40)
    evaluation_type: Optional[str] = Field(None, max_length=40)
    evaluation_config: Optional[Any] = None
    resource_overrides: Optional[Any] = None
    starter_files: Optional[Any] = None
    entry_point: Optional[str] = Field(None, max_length=120)
    max_score: Optional[float] = Field(None, gt=0, le=1000)
    test_cases: Optional[List[TestCaseUpdateItem]] = Field(None, max_length=MAX_TOTAL_TEST_CASES)
    additional_test_cases: Optional[List[AdditionalTestCaseInput]] = Field(
        None, max_length=MAX_ADDITIONAL_TEST_CASES
    )


class AssignmentUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=3, max_length=200)
    description: Optional[str] = None
    start_date: Optional[datetime] = None
    deadline: Optional[datetime] = None
    allow_copy_paste: Optional[bool] = None
    problem_ids: Optional[List[int]] = None
    student_ids: Optional[List[int]] = None
    penalty_policy: Optional[Dict[str, Any]] = None


class CodingTestUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=3, max_length=200)
    description: Optional[str] = None
    duration: Optional[int] = Field(None, ge=5, le=360)
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    allow_copy_paste: Optional[bool] = None
    problem_ids: Optional[List[int]] = None
    penalty_policy: Optional[Dict[str, Any]] = None


class AcademicPracticalUpdate(BaseModel):
    practical_number: Optional[int] = Field(None, ge=1, le=200)
    title: Optional[str] = Field(None, min_length=2, max_length=200)
    subject_name: Optional[str] = Field(None, min_length=2, max_length=150)
    subject_code: Optional[str] = Field(None, max_length=50)
    semester: Optional[str] = Field(None, max_length=50)
    description: Optional[str] = None
    objectives: Optional[str] = None
    problem_id: Optional[int] = None
    start_date: Optional[datetime] = None
    deadline: Optional[datetime] = None
    max_marks: Optional[float] = Field(None, gt=0, le=500)
    student_ids: Optional[List[int]] = None
    penalty_policy: Optional[Dict[str, Any]] = None


class ArchiveResult(BaseModel):
    id: int
    entity: str
    archived: bool = True
    archived_at: datetime
    message: str
    deleted_counts: Optional[Dict[str, int]] = None
    reclaimed_bytes: int = 0
    reclaimed_mb: float = 0.0


ACTIVE_GRADING_STATUSES = ("Pending Evaluation", "Running")


def _sub_payload_bytes(db: Session, sub_filter) -> int:
    val = (
        db.query(
            func.coalesce(func.sum(func.length(Submission.code)), 0)
            + func.coalesce(func.sum(func.length(Submission.files_json)), 0)
        )
        .filter(sub_filter)
        .scalar()
        or 0
    )
    return int(val)


def _delete_activity_penalties(db: Session, activity_type: str, activity_id: int) -> int:
    pen_ids = [
        pid
        for (pid,) in db.query(StudentPenalty.id)
        .filter(StudentPenalty.activity_type == activity_type, StudentPenalty.activity_id == activity_id)
        .all()
    ]
    if pen_ids:
        db.query(PenaltyEvent).filter(PenaltyEvent.student_penalty_id.in_(pen_ids)).delete(synchronize_session=False)
    cnt = (
        db.query(StudentPenalty)
        .filter(StudentPenalty.activity_type == activity_type, StudentPenalty.activity_id == activity_id)
        .delete(synchronize_session=False)
    )
    db.query(PenaltyPolicy).filter(
        PenaltyPolicy.activity_type == activity_type, PenaltyPolicy.activity_id == activity_id
    ).delete(synchronize_session=False)
    return int(cnt or 0)


def _validate_date_range(start: Optional[datetime], end: Optional[datetime], start_name: str, end_name: str) -> None:
    if start is not None and end is not None:
        s = start.replace(tzinfo=None) if start.tzinfo else start
        e = end.replace(tzinfo=None) if end.tzinfo else end
        if e < s:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{end_name} must be after {start_name}.",
            )


def _assert_content_authorized(db: Session, current_user: User, entity_type: str, entity: Any) -> None:
    """
    Enforce strict ownership / course-editor authorization:
    - Admins: always authorized.
    - Creator (`entity.created_by == current_user.id`): always authorized.
    - Co-teacher with owner/editor role on a course containing this activity: authorized.
    - Otherwise: 403 Forbidden (prevents unauthorized cross-teacher edits/deletes).
    """
    if (current_user.role or "").lower() == "admin":
        return
    if getattr(entity, "created_by", None) == current_user.id:
        return
    mapped_cids = [
        cid
        for (cid,) in db.query(CourseActivity.course_id)
        .filter(CourseActivity.activity_type == entity_type, CourseActivity.activity_id == entity.id)
        .all()
    ]
    for cid in mapped_cids:
        role = get_teacher_course_role(db, cid, current_user)
        if role in ("admin", "owner", "editor"):
            return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=f"You are not authorized to modify or delete this {entity_type.replace('_', ' ')}.",
    )


@router.get("/teacher/content/{entity_type}/{entity_id}/impact", tags=["Teacher CRUD"])
def get_content_deletion_impact(
    entity_type: str,
    entity_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    """Inspect references, assigned students, submissions, attachments, and reclaimable storage before editing/deleting."""
    if entity_type == "problem":
        obj = db.query(Problem).filter(Problem.id == entity_id, Problem.archived_at.is_(None)).first()
        if not obj:
            raise HTTPException(status_code=404, detail="Problem not found.")
        _assert_content_authorized(db, current_user, "problem", obj)
        asgn_refs = db.query(func.count(AssignmentProblem.id)).filter(AssignmentProblem.problem_id == obj.id).scalar() or 0
        test_refs = db.query(func.count(CodingTestProblem.id)).filter(CodingTestProblem.problem_id == obj.id).scalar() or 0
        prac_refs = db.query(func.count(AcademicPractical.id)).filter(AcademicPractical.problem_id == obj.id, AcademicPractical.archived_at.is_(None)).scalar() or 0
        subs = db.query(func.count(Submission.id)).filter(Submission.problem_id == obj.id).scalar() or 0
        active_grading = db.query(func.count(Submission.id)).filter(Submission.problem_id == obj.id, Submission.status.in_(ACTIVE_GRADING_STATUSES)).scalar() or 0
        ds_bytes = db.query(func.coalesce(func.sum(func.length(ProblemDataset.content_b64)), 0)).filter(ProblemDataset.problem_id == obj.id).scalar() or 0
        reclaim_bytes = _sub_payload_bytes(db, Submission.problem_id == obj.id) + int(ds_bytes)
        total_refs = int(asgn_refs) + int(test_refs) + int(prac_refs)
        can_perm = (total_refs == 0 and int(active_grading) == 0)
        block_reason = None
        if total_refs > 0:
            block_reason = "This coding question is still referenced by active assignments, coding tests, or practicals. Remove those references or archive it instead."
        elif active_grading > 0:
            block_reason = "Submissions for this question are currently being graded. Wait for grading to complete before deleting."
        return {
            "entity_type": "problem",
            "entity_id": obj.id,
            "title": obj.title,
            "referenced_by_assignments": int(asgn_refs),
            "referenced_by_tests": int(test_refs),
            "referenced_by_practicals": int(prac_refs),
            "referencing_assignments": int(asgn_refs),
            "referencing_coding_tests": int(test_refs),
            "referencing_practicals": int(prac_refs),
            "total_references": total_refs,
            "submissions_count": int(subs),
            "has_student_records": int(subs) > 0,
            "estimated_reclaimable_bytes": reclaim_bytes,
            "estimated_reclaimable_mb": round(reclaim_bytes / (1024 * 1024), 3),
            "can_permanently_delete": can_perm,
            "block_reason": block_reason,
            "recommended_action": "delete" if (can_perm and int(subs) == 0) else "archive",
        }
    if entity_type == "assignment":
        obj = db.query(Assignment).filter(Assignment.id == entity_id, Assignment.archived_at.is_(None)).first()
        if not obj:
            raise HTTPException(status_code=404, detail="Assignment not found.")
        _assert_content_authorized(db, current_user, "assignment", obj)
        assigned = db.query(func.count(AssignmentStudent.id)).filter(AssignmentStudent.assignment_id == obj.id).scalar() or 0
        subs = db.query(func.count(Submission.id)).filter(Submission.assignment_id == obj.id).scalar() or 0
        active_grading = db.query(func.count(Submission.id)).filter(Submission.assignment_id == obj.id, Submission.status.in_(ACTIVE_GRADING_STATUSES)).scalar() or 0
        reclaim_bytes = _sub_payload_bytes(db, Submission.assignment_id == obj.id)
        can_perm = int(active_grading) == 0
        block_reason = "Submissions for this assignment are currently being graded." if not can_perm else None
        return {
            "entity_type": "assignment",
            "entity_id": obj.id,
            "title": obj.title,
            "assigned_students": int(assigned),
            "submissions_count": int(subs),
            "has_student_records": int(subs) > 0,
            "estimated_reclaimable_bytes": reclaim_bytes,
            "estimated_reclaimable_mb": round(reclaim_bytes / (1024 * 1024), 3),
            "can_permanently_delete": can_perm,
            "block_reason": block_reason,
            "recommended_action": "delete" if int(subs) == 0 else "archive",
        }
    if entity_type == "practical":
        obj = db.query(AcademicPractical).filter(AcademicPractical.id == entity_id, AcademicPractical.archived_at.is_(None)).first()
        if not obj:
            raise HTTPException(status_code=404, detail="Academic practical not found.")
        _assert_content_authorized(db, current_user, "practical", obj)
        assigned = db.query(func.count(AcademicPracticalStudent.id)).filter(AcademicPracticalStudent.practical_id == obj.id).scalar() or 0
        submitted = db.query(func.count(AcademicPracticalStudent.id)).filter(AcademicPracticalStudent.practical_id == obj.id, AcademicPracticalStudent.submitted_at.isnot(None)).scalar() or 0
        evaluated = db.query(func.count(AcademicPracticalStudent.id)).filter(AcademicPracticalStudent.practical_id == obj.id, AcademicPracticalStudent.marks_obtained.isnot(None)).scalar() or 0
        attachments = db.query(func.count(AcademicPracticalStudent.id)).filter(AcademicPracticalStudent.practical_id == obj.id, AcademicPracticalStudent.attachment_content_b64.isnot(None)).scalar() or 0
        att_bytes = db.query(func.coalesce(func.sum(func.length(AcademicPracticalStudent.attachment_content_b64)), 0)).filter(AcademicPracticalStudent.practical_id == obj.id).scalar() or 0
        subs = db.query(func.count(Submission.id)).filter(Submission.practical_id == obj.id).scalar() or 0
        active_grading = db.query(func.count(Submission.id)).filter(Submission.practical_id == obj.id, Submission.status.in_(ACTIVE_GRADING_STATUSES)).scalar() or 0
        reclaim_bytes = _sub_payload_bytes(db, Submission.practical_id == obj.id) + int(att_bytes)
        can_perm = int(active_grading) == 0
        has_records = (int(submitted) > 0 or int(evaluated) > 0 or int(subs) > 0)
        block_reason = "Submissions for this practical are currently being graded." if not can_perm else None
        return {
            "entity_type": "practical",
            "entity_id": obj.id,
            "title": f"Practical #{obj.practical_number}: {obj.title}",
            "assigned_students": int(assigned),
            "submitted_count": int(submitted),
            "evaluated_count": int(evaluated),
            "attachments_count": int(attachments),
            "submissions_count": int(subs),
            "has_student_records": has_records,
            "estimated_reclaimable_bytes": reclaim_bytes,
            "estimated_reclaimable_mb": round(reclaim_bytes / (1024 * 1024), 3),
            "can_permanently_delete": can_perm,
            "block_reason": block_reason,
            "recommended_action": "delete" if not has_records else "archive",
        }
    if entity_type == "coding_test":
        obj = db.query(CodingTest).filter(CodingTest.id == entity_id, CodingTest.archived_at.is_(None)).first()
        if not obj:
            raise HTTPException(status_code=404, detail="Coding test not found.")
        _assert_content_authorized(db, current_user, "coding_test", obj)
        assigned = db.query(func.count(CodingTestStudent.id)).filter(CodingTestStudent.coding_test_id == obj.id).scalar() or 0
        completed = db.query(func.count(CodingTestStudent.id)).filter(CodingTestStudent.coding_test_id == obj.id, CodingTestStudent.status.in_(("submitted", "completed"))).scalar() or 0
        in_progress = db.query(func.count(CodingTestStudent.id)).filter(CodingTestStudent.coding_test_id == obj.id, CodingTestStudent.status == "in_progress").scalar() or 0
        subs = db.query(func.count(Submission.id)).filter(Submission.coding_test_id == obj.id).scalar() or 0
        active_grading = db.query(func.count(Submission.id)).filter(Submission.coding_test_id == obj.id, Submission.status.in_(ACTIVE_GRADING_STATUSES)).scalar() or 0
        reclaim_bytes = _sub_payload_bytes(db, Submission.coding_test_id == obj.id)
        can_perm = (int(in_progress) == 0 and int(active_grading) == 0)
        has_records = (int(completed) > 0 or int(subs) > 0)
        block_reason = None
        if int(in_progress) > 0:
            block_reason = f"{in_progress} student(s) are currently attempting this coding test. Close or cancel active attempts before permanently deleting."
        elif int(active_grading) > 0:
            block_reason = "Test submissions are currently being graded. Wait for grading to complete before deleting."
        return {
            "entity_type": "coding_test",
            "entity_id": obj.id,
            "title": obj.title,
            "assigned_students": int(assigned),
            "completed_attempts": int(completed),
            "in_progress_attempts": int(in_progress),
            "submissions_count": int(subs),
            "has_student_records": has_records,
            "estimated_reclaimable_bytes": reclaim_bytes,
            "estimated_reclaimable_mb": round(reclaim_bytes / (1024 * 1024), 3),
            "can_permanently_delete": can_perm,
            "block_reason": block_reason,
            "recommended_action": "delete" if (can_perm and not has_records) else "archive",
        }
    raise HTTPException(status_code=400, detail="Unsupported entity_type. Use problem, assignment, practical, or coding_test.")


# =========================================================
# 1. PROBLEM BANK: EDIT & SOFT-DELETE
# =========================================================

def _update_problem_impl(
    problem_id: int,
    payload: ProblemUpdate,
    request: Request,
    db: Session,
    current_user: User,
) -> ProblemResponse:
    import main as main_mod

    prob = db.query(Problem).filter(Problem.id == problem_id, Problem.archived_at.is_(None)).first()
    if not prob:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")
    _assert_content_authorized(db, current_user, "problem", prob)

    data = payload.model_dump(exclude_unset=True)
    if "environment_id" in data and data["environment_id"] is not None:
        try:
            env_obj = get_environment(data["environment_id"].strip())
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        prob.environment_id = env_obj.id
    if "evaluation_type" in data and data["evaluation_type"] is not None:
        ev = data["evaluation_type"].strip()
        if ev not in SUPPORTED_EVALUATION_TYPES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported evaluation_type '{ev}'. Allowed: {', '.join(SUPPORTED_EVALUATION_TYPES)}.",
            )
        prob.evaluation_type = ev

    for field in ("title", "description", "difficulty", "topic", "input_format", "output_format",
                  "constraints", "examples", "problem_type", "entry_point"):
        if field in data:
            val = data[field]
            setattr(prob, field, val.strip() if isinstance(val, str) and field in ("title", "topic") else val)

    for json_field in ("evaluation_config", "resource_overrides", "starter_files"):
        if json_field in data:
            setattr(prob, json_field, main_mod._serialize_json_field(data[json_field]))

    if "max_score" in data and data["max_score"] is not None:
        prob.max_score = float(data["max_score"])

    if payload.test_cases is not None:
        combined_count = len(payload.test_cases) + len(payload.additional_test_cases or [])
        if combined_count > MAX_TOTAL_TEST_CASES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"A problem can have at most {MAX_TOTAL_TEST_CASES} test cases in total.",
            )
        if combined_count == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A problem must have at least one test case.",
            )
        has_public = any(not tc.is_hidden for tc in payload.test_cases) or any(
            not atc.is_hidden for atc in (payload.additional_test_cases or [])
        )
        if not has_public:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A problem must keep at least one public sample test case.",
            )

        existing_active = {
            tc.id: tc
            for tc in db.query(TestCase)
            .filter(TestCase.problem_id == prob.id, TestCase.archived_at.is_(None))
            .all()
        }
        kept_ids: set[int] = set()
        for tc_item in payload.test_cases:
            if not (tc_item.input or "").strip() and not (tc_item.expected_output or "").strip():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Test cases cannot have both empty input and empty expected output.",
                )
            if tc_item.id is not None and tc_item.id in existing_active:
                existing_tc = existing_active[tc_item.id]
                existing_tc.input = tc_item.input
                existing_tc.expected_output = tc_item.expected_output
                existing_tc.is_hidden = bool(tc_item.is_hidden)
                kept_ids.add(tc_item.id)
            else:
                db.add(
                    TestCase(
                        problem_id=prob.id,
                        input=tc_item.input,
                        expected_output=tc_item.expected_output,
                        is_hidden=bool(tc_item.is_hidden),
                    )
                )

        if payload.additional_test_cases:
            for atc in payload.additional_test_cases:
                db.add(
                    TestCase(
                        problem_id=prob.id,
                        input=atc.input,
                        expected_output=atc.expected_output,
                        is_hidden=bool(atc.is_hidden),
                    )
                )

        now_arch = datetime.utcnow()
        for old_id, old_tc in existing_active.items():
            if old_id in kept_ids:
                continue
            has_results = (
                db.query(SubmissionResult.id)
                .filter(SubmissionResult.test_case_id == old_id)
                .first()
                is not None
            )
            if has_results:
                old_tc.archived_at = now_arch
            else:
                db.delete(old_tc)
    elif payload.additional_test_cases:
        current_active_cnt = (
            db.query(func.count(TestCase.id))
            .filter(TestCase.problem_id == prob.id, TestCase.archived_at.is_(None))
            .scalar()
            or 0
        )
        if int(current_active_cnt) + len(payload.additional_test_cases) > MAX_TOTAL_TEST_CASES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"A problem can have at most {MAX_TOTAL_TEST_CASES} test cases in total.",
            )
        for atc in payload.additional_test_cases:
            db.add(
                TestCase(
                    problem_id=prob.id,
                    input=atc.input,
                    expected_output=atc.expected_output,
                    is_hidden=bool(atc.is_hidden),
                )
            )

    db.commit()
    db.refresh(prob)
    audit("problem_updated", ip=client_ip(request), actor_id=current_user.id,
          actor_role=current_user.role, target_id=prob.id)
    return main_mod._build_public_problem_response(prob)


@router.put("/problems/{problem_id}", response_model=ProblemResponse, tags=["Problems"])
def replace_problem(
    problem_id: int, payload: ProblemUpdate, request: Request,
    db: Session = Depends(get_db), current_user: User = Depends(require_teacher),
):
    return _update_problem_impl(problem_id, payload, request, db, current_user)


@router.patch("/problems/{problem_id}", response_model=ProblemResponse, tags=["Problems"])
def patch_problem(
    problem_id: int, payload: ProblemUpdate, request: Request,
    db: Session = Depends(get_db), current_user: User = Depends(require_teacher),
):
    return _update_problem_impl(problem_id, payload, request, db, current_user)


@router.delete("/problems/{problem_id}", response_model=ArchiveResult, tags=["Problems"])
def archive_problem(
    problem_id: int, request: Request,
    permanent: bool = Query(False),
    db: Session = Depends(get_db), current_user: User = Depends(require_teacher),
):
    """Archive a coding practice question (default) or permanently delete it and its exclusive records."""
    prob = db.query(Problem).filter(Problem.id == problem_id, Problem.archived_at.is_(None)).first()
    if not prob:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")
    _assert_content_authorized(db, current_user, "problem", prob)
    now = datetime.utcnow()
    if permanent:
        # Shared-question safeguard: never delete if referenced by assignments, tests, or practicals
        has_activity_refs = (
            db.query(AssignmentProblem.id).filter(AssignmentProblem.problem_id == prob.id).first() is not None
            or db.query(CodingTestProblem.id).filter(CodingTestProblem.problem_id == prob.id).first() is not None
            or db.query(AcademicPractical.id).filter(AcademicPractical.problem_id == prob.id).first() is not None
        )
        if has_activity_refs:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot permanently delete a coding question that is still referenced by assignments, coding tests, or practicals. Archive it instead.",
            )
        if db.query(Submission.id).filter(Submission.problem_id == prob.id, Submission.status.in_(ACTIVE_GRADING_STATUSES)).first() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot delete while submissions for this question are still being graded.",
            )
        pid = prob.id
        ds_bytes = db.query(func.coalesce(func.sum(func.length(ProblemDataset.content_b64)), 0)).filter(ProblemDataset.problem_id == pid).scalar() or 0
        reclaimed_bytes = _sub_payload_bytes(db, Submission.problem_id == pid) + int(ds_bytes)
        sub_ids = [sid for (sid,) in db.query(Submission.id).filter(Submission.problem_id == pid).all()]
        deleted_counts = {
            "submission_results": db.query(SubmissionResult).filter(SubmissionResult.submission_id.in_(sub_ids)).delete(synchronize_session=False) if sub_ids else 0,
            "submissions": db.query(Submission).filter(Submission.problem_id == pid).delete(synchronize_session=False),
            "test_cases": db.query(TestCase).filter(TestCase.problem_id == pid).delete(synchronize_session=False),
            "datasets": db.query(ProblemDataset).filter(ProblemDataset.problem_id == pid).delete(synchronize_session=False),
            "course_activities": db.query(CourseActivity).filter(CourseActivity.activity_type == "problem", CourseActivity.activity_id == pid).delete(synchronize_session=False),
        }
        db.query(Problem).filter(Problem.id == pid).delete(synchronize_session=False)
        audit(
            "problem_permanently_deleted",
            ip=client_ip(request),
            actor_id=current_user.id,
            actor_role=current_user.role,
            target_id=pid,
            db=db,
            deleted_counts=deleted_counts,
            reclaimed_bytes=reclaimed_bytes,
        )
        db.commit()
        return ArchiveResult(
            id=pid,
            entity="problem",
            archived=False,
            archived_at=now,
            message="Coding practice question and its exclusive submissions/test cases permanently deleted.",
            deleted_counts=deleted_counts,
            reclaimed_bytes=reclaimed_bytes,
            reclaimed_mb=round(reclaimed_bytes / (1024 * 1024), 3),
        )
    prob.archived_at = now
    audit("problem_archived", ip=client_ip(request), actor_id=current_user.id,
          actor_role=current_user.role, target_id=prob.id, db=db)
    db.commit()
    return ArchiveResult(
        id=prob.id, entity="problem", archived_at=now,
        message="Problem archived from active question bank. Existing student submissions are preserved.",
    )


# =========================================================
# 2. ASSIGNMENTS: EDIT & SOFT-DELETE
# =========================================================

def _update_assignment_impl(
    assignment_id: int,
    payload: AssignmentUpdate,
    request: Request,
    db: Session,
    current_user: User,
) -> AssignmentResponse:
    import main as main_mod

    asgn = db.query(Assignment).filter(Assignment.id == assignment_id, Assignment.archived_at.is_(None)).first()
    if not asgn:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found.")
    _assert_content_authorized(db, current_user, "assignment", asgn)

    data = payload.model_dump(exclude_unset=True)
    new_start = data.get("start_date", asgn.start_date)
    new_deadline = data.get("deadline", asgn.deadline)
    _validate_date_range(new_start, new_deadline, "start_date", "deadline")

    if "title" in data and data["title"] is not None:
        asgn.title = data["title"].strip()
    if "description" in data:
        asgn.description = data["description"]
    if "start_date" in data:
        asgn.start_date = data["start_date"]
    if "deadline" in data:
        asgn.deadline = data["deadline"]
    if "allow_copy_paste" in data and data["allow_copy_paste"] is not None:
        asgn.allow_copy_paste = bool(data["allow_copy_paste"])

    if "problem_ids" in data and data["problem_ids"] is not None:
        desired = list(dict.fromkeys(data["problem_ids"]))
        valid_probs = {
            p.id for p in db.query(Problem.id).filter(Problem.id.in_(desired), Problem.archived_at.is_(None)).all()
        } if desired else set()
        if len(valid_probs) != len(desired):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="One or more problem_ids do not exist.")
        existing_map = {ap.problem_id: ap for ap in asgn.problems}
        for pid, ap in list(existing_map.items()):
            if pid not in valid_probs:
                db.delete(ap)
        for pid in desired:
            if pid not in existing_map:
                db.add(AssignmentProblem(assignment_id=asgn.id, problem_id=pid, marks=10.0))

    if "student_ids" in data and data["student_ids"] is not None:
        desired_sids = list(dict.fromkeys(data["student_ids"]))
        valid_sids = {
            u.id for u in db.query(User.id).filter(User.id.in_(desired_sids), User.role == "student").all()
        } if desired_sids else set()
        existing_smap = {st.student_id: st for st in asgn.students}
        # Only remove students who have not yet submitted to this assignment (preserves records)
        submitted_sids = {
            uid for (uid,) in db.query(Submission.user_id).filter(Submission.assignment_id == asgn.id).distinct().all()
        }
        for sid, st_row in list(existing_smap.items()):
            if sid not in valid_sids and sid not in submitted_sids:
                db.delete(st_row)
        for sid in desired_sids:
            if sid in valid_sids and sid not in existing_smap:
                db.add(AssignmentStudent(assignment_id=asgn.id, student_id=sid, status="assigned"))

    if "penalty_policy" in data and isinstance(data["penalty_policy"], dict):
        upsert_policy(db, "assignment", asgn.id, data["penalty_policy"], actor_id=current_user.id)
        sync_activity_penalties(db, "assignment", asgn.id)

    db.commit()
    db.refresh(asgn)
    audit("assignment_updated", ip=client_ip(request), actor_id=current_user.id,
          actor_role=current_user.role, target_id=asgn.id)
    return main_mod._build_assignment_response(asgn, db=db)


@router.put("/assignments/{assignment_id}", response_model=AssignmentResponse, tags=["Assignments"])
def replace_assignment(
    assignment_id: int, payload: AssignmentUpdate, request: Request,
    db: Session = Depends(get_db), current_user: User = Depends(require_teacher),
):
    return _update_assignment_impl(assignment_id, payload, request, db, current_user)


@router.patch("/assignments/{assignment_id}", response_model=AssignmentResponse, tags=["Assignments"])
def patch_assignment(
    assignment_id: int, payload: AssignmentUpdate, request: Request,
    db: Session = Depends(get_db), current_user: User = Depends(require_teacher),
):
    return _update_assignment_impl(assignment_id, payload, request, db, current_user)


@router.delete("/assignments/{assignment_id}", response_model=ArchiveResult, tags=["Assignments"])
def archive_assignment(
    assignment_id: int, request: Request,
    permanent: bool = Query(False),
    db: Session = Depends(get_db), current_user: User = Depends(require_teacher),
):
    """Archive an assignment (default) or permanently delete it and its exclusive student records."""
    asgn = db.query(Assignment).filter(Assignment.id == assignment_id, Assignment.archived_at.is_(None)).first()
    if not asgn:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found.")
    _assert_content_authorized(db, current_user, "assignment", asgn)
    now = datetime.utcnow()
    if permanent:
        if db.query(Submission.id).filter(Submission.assignment_id == asgn.id, Submission.status.in_(ACTIVE_GRADING_STATUSES)).first() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot delete while submissions for this assignment are still being graded.",
            )
        aid = asgn.id
        reclaimed_bytes = _sub_payload_bytes(db, Submission.assignment_id == aid)
        sub_ids = [sid for (sid,) in db.query(Submission.id).filter(Submission.assignment_id == aid).all()]
        deleted_counts = {
            "submission_results": db.query(SubmissionResult).filter(SubmissionResult.submission_id.in_(sub_ids)).delete(synchronize_session=False) if sub_ids else 0,
            "submissions": db.query(Submission).filter(Submission.assignment_id == aid).delete(synchronize_session=False),
            "student_penalties": _delete_activity_penalties(db, "assignment", aid),
            "assignment_students": db.query(AssignmentStudent).filter(AssignmentStudent.assignment_id == aid).delete(synchronize_session=False),
            "assignment_problems": db.query(AssignmentProblem).filter(AssignmentProblem.assignment_id == aid).delete(synchronize_session=False),
            "course_activities": db.query(CourseActivity).filter(CourseActivity.activity_type == "assignment", CourseActivity.activity_id == aid).delete(synchronize_session=False),
        }
        db.query(Assignment).filter(Assignment.id == aid).delete(synchronize_session=False)
        audit(
            "assignment_permanently_deleted",
            ip=client_ip(request),
            actor_id=current_user.id,
            actor_role=current_user.role,
            target_id=aid,
            db=db,
            deleted_counts=deleted_counts,
            reclaimed_bytes=reclaimed_bytes,
        )
        db.commit()
        return ArchiveResult(
            id=aid,
            entity="assignment",
            archived=False,
            archived_at=now,
            message="Assignment and its exclusive student submissions/records permanently deleted. Shared problems preserved.",
            deleted_counts=deleted_counts,
            reclaimed_bytes=reclaimed_bytes,
            reclaimed_mb=round(reclaimed_bytes / (1024 * 1024), 3),
        )
    asgn.archived_at = now
    audit("assignment_archived", ip=client_ip(request), actor_id=current_user.id,
          actor_role=current_user.role, target_id=asgn.id, db=db)
    db.commit()
    return ArchiveResult(
        id=asgn.id, entity="assignment", archived_at=now,
        message="Assignment archived. Existing student submissions are preserved.",
    )


# =========================================================
# 3. CODING TESTS: EDIT & SOFT-DELETE (WITH ATTEMPT SAFEGUARDS)
# =========================================================

def _update_coding_test_impl(
    test_id: int,
    payload: CodingTestUpdate,
    request: Request,
    db: Session,
    current_user: User,
) -> CodingTestResponse:
    import main as main_mod

    test = db.query(CodingTest).filter(CodingTest.id == test_id, CodingTest.archived_at.is_(None)).first()
    if not test:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coding test not found.")
    _assert_content_authorized(db, current_user, "coding_test", test)

    data = payload.model_dump(exclude_unset=True)
    new_start = data.get("start_time", test.start_time)
    new_end = data.get("end_time", test.end_time)
    _validate_date_range(new_start, new_end, "start_time", "end_time")

    has_attempts = (
        db.query(CodingTestStudent.id)
        .filter(
            CodingTestStudent.coding_test_id == test.id,
            (CodingTestStudent.status != "not_started") | (CodingTestStudent.started_at.isnot(None)),
        )
        .first()
        is not None
        or db.query(Submission.id).filter(Submission.coding_test_id == test.id).first() is not None
    )

    if has_attempts:
        # Safeguard: do not shorten duration for a test students have already attempted.
        if "duration" in data and data["duration"] is not None and test.duration and data["duration"] < test.duration:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot reduce test duration after students have already started or completed attempts.",
            )

    if "title" in data and data["title"] is not None:
        test.title = data["title"].strip()
    if "description" in data:
        test.description = data["description"]
    if "duration" in data and data["duration"] is not None:
        test.duration = int(data["duration"])
    if "start_time" in data:
        test.start_time = data["start_time"]
    if "end_time" in data:
        test.end_time = data["end_time"]
    if "allow_copy_paste" in data and data["allow_copy_paste"] is not None:
        test.allow_copy_paste = bool(data["allow_copy_paste"])

    if "problem_ids" in data and data["problem_ids"] is not None:
        desired = list(dict.fromkeys(data["problem_ids"]))
        valid_probs = {
            p.id for p in db.query(Problem.id).filter(Problem.id.in_(desired), Problem.archived_at.is_(None)).all()
        } if desired else set()
        if len(valid_probs) != len(desired):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="One or more problem_ids do not exist.")

        # Safeguard: never remove a problem that already has student submissions in this test.
        submitted_pids = {
            pid for (pid,) in db.query(Submission.problem_id).filter(Submission.coding_test_id == test.id).distinct().all()
        }
        existing_map = {ctp.problem_id: ctp for ctp in test.problems}
        blocked_removals = [pid for pid in existing_map if pid not in valid_probs and pid in submitted_pids]
        if blocked_removals:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot remove problems that already have student submissions in this coding test.",
            )
        for pid, ctp in list(existing_map.items()):
            if pid not in valid_probs:
                db.delete(ctp)
        for pid in desired:
            if pid not in existing_map:
                db.add(CodingTestProblem(coding_test_id=test.id, problem_id=pid, marks=10.0))

    if "penalty_policy" in data and isinstance(data["penalty_policy"], dict):
        upsert_policy(db, "coding_test", test.id, data["penalty_policy"], actor_id=current_user.id)
        sync_activity_penalties(db, "coding_test", test.id)

    db.commit()
    db.refresh(test)
    audit("coding_test_updated", ip=client_ip(request), actor_id=current_user.id,
          actor_role=current_user.role, target_id=test.id)
    return main_mod._build_coding_test_response(test, db=db)


@router.put("/coding-tests/{test_id}", response_model=CodingTestResponse, tags=["Coding Tests"])
def replace_coding_test(
    test_id: int, payload: CodingTestUpdate, request: Request,
    db: Session = Depends(get_db), current_user: User = Depends(require_teacher),
):
    return _update_coding_test_impl(test_id, payload, request, db, current_user)


@router.patch("/coding-tests/{test_id}", response_model=CodingTestResponse, tags=["Coding Tests"])
def patch_coding_test(
    test_id: int, payload: CodingTestUpdate, request: Request,
    db: Session = Depends(get_db), current_user: User = Depends(require_teacher),
):
    return _update_coding_test_impl(test_id, payload, request, db, current_user)


@router.delete("/coding-tests/{test_id}", response_model=ArchiveResult, tags=["Coding Tests"])
def archive_coding_test(
    test_id: int, request: Request,
    permanent: bool = Query(False),
    db: Session = Depends(get_db), current_user: User = Depends(require_teacher),
):
    """Archive a coding test (default) or permanently delete it when no students are actively attempting it."""
    test = db.query(CodingTest).filter(CodingTest.id == test_id, CodingTest.archived_at.is_(None)).first()
    if not test:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coding test not found.")
    _assert_content_authorized(db, current_user, "coding_test", test)
    now = datetime.utcnow()
    if permanent:
        in_progress = (
            db.query(CodingTestStudent.id)
            .filter(CodingTestStudent.coding_test_id == test.id, CodingTestStudent.status == "in_progress")
            .first()
        )
        if in_progress is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot permanently delete a coding test while students are actively attempting it. Close or cancel active attempts first.",
            )
        if db.query(Submission.id).filter(Submission.coding_test_id == test.id, Submission.status.in_(ACTIVE_GRADING_STATUSES)).first() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot delete while submissions for this coding test are still being graded.",
            )
        tid = test.id
        reclaimed_bytes = _sub_payload_bytes(db, Submission.coding_test_id == tid)
        sub_ids = [sid for (sid,) in db.query(Submission.id).filter(Submission.coding_test_id == tid).all()]
        deleted_counts = {
            "submission_results": db.query(SubmissionResult).filter(SubmissionResult.submission_id.in_(sub_ids)).delete(synchronize_session=False) if sub_ids else 0,
            "proctoring_events": db.query(ProctoringEvent).filter(ProctoringEvent.coding_test_id == tid).delete(synchronize_session=False),
            "student_penalties": _delete_activity_penalties(db, "coding_test", tid),
            "submissions": db.query(Submission).filter(Submission.coding_test_id == tid).delete(synchronize_session=False),
            "coding_test_students": db.query(CodingTestStudent).filter(CodingTestStudent.coding_test_id == tid).delete(synchronize_session=False),
            "coding_test_problems": db.query(CodingTestProblem).filter(CodingTestProblem.coding_test_id == tid).delete(synchronize_session=False),
            "course_activities": db.query(CourseActivity).filter(CourseActivity.activity_type == "coding_test", CourseActivity.activity_id == tid).delete(synchronize_session=False),
        }
        db.query(CodingTest).filter(CodingTest.id == tid).delete(synchronize_session=False)
        audit(
            "coding_test_permanently_deleted",
            ip=client_ip(request),
            actor_id=current_user.id,
            actor_role=current_user.role,
            target_id=tid,
            db=db,
            deleted_counts=deleted_counts,
            reclaimed_bytes=reclaimed_bytes,
        )
        db.commit()
        return ArchiveResult(
            id=tid,
            entity="coding_test",
            archived=False,
            archived_at=now,
            message="Coding test and its exclusive attempts, submissions, and proctoring logs permanently deleted. Shared problems preserved.",
            deleted_counts=deleted_counts,
            reclaimed_bytes=reclaimed_bytes,
            reclaimed_mb=round(reclaimed_bytes / (1024 * 1024), 3),
        )
    test.archived_at = now
    audit("coding_test_archived", ip=client_ip(request), actor_id=current_user.id,
          actor_role=current_user.role, target_id=test.id, db=db)
    db.commit()
    return ArchiveResult(
        id=test.id, entity="coding_test", archived_at=now,
        message="Coding test archived. Existing student attempts and scores are preserved.",
    )


# =========================================================
# 4. ACADEMIC PRACTICALS: EDIT & SOFT-DELETE
# =========================================================

def _update_practical_impl(
    practical_id: int,
    payload: AcademicPracticalUpdate,
    request: Request,
    db: Session,
    current_user: User,
) -> AcademicPracticalResponse:
    import main as main_mod

    prac = db.query(AcademicPractical).filter(
        AcademicPractical.id == practical_id, AcademicPractical.archived_at.is_(None)
    ).first()
    if not prac:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Academic practical not found.")
    _assert_content_authorized(db, current_user, "practical", prac)

    data = payload.model_dump(exclude_unset=True)
    new_start = data.get("start_date", prac.start_date)
    new_deadline = data.get("deadline", prac.deadline)
    _validate_date_range(new_start, new_deadline, "start_date", "deadline")

    if "problem_id" in data and data["problem_id"] is not None:
        prob = db.query(Problem).filter(Problem.id == data["problem_id"], Problem.archived_at.is_(None)).first()
        if not prob:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Associated coding problem not found.")
        prac.problem_id = prob.id
    elif "problem_id" in data and data["problem_id"] is None:
        prac.problem_id = None

    for field in ("title", "subject_name", "subject_code", "semester", "description", "objectives"):
        if field in data:
            val = data[field]
            setattr(prac, field, val.strip() if isinstance(val, str) else val)

    if "practical_number" in data and data["practical_number"] is not None:
        prac.practical_number = int(data["practical_number"])
    if "start_date" in data:
        prac.start_date = data["start_date"]
    if "deadline" in data:
        prac.deadline = data["deadline"]
    if "max_marks" in data and data["max_marks"] is not None:
        prac.max_marks = float(data["max_marks"])

    if "student_ids" in data and data["student_ids"] is not None:
        desired_sids = list(dict.fromkeys(data["student_ids"]))
        valid_sids = {
            u.id for u in db.query(User.id).filter(User.id.in_(desired_sids), User.role == "student").all()
        } if desired_sids else set()
        existing_smap = {ps.student_id: ps for ps in prac.students}
        for sid, ps in list(existing_smap.items()):
            # Safeguard: keep student records that already have submissions or evaluations.
            if sid not in valid_sids and ps.submitted_at is None and ps.marks_obtained is None and ps.submission_id is None:
                db.delete(ps)
        for sid in desired_sids:
            if sid in valid_sids and sid not in existing_smap:
                db.add(AcademicPracticalStudent(practical_id=prac.id, student_id=sid, status="Not Started"))

    if "penalty_policy" in data and isinstance(data["penalty_policy"], dict):
        upsert_policy(db, "practical", prac.id, data["penalty_policy"], actor_id=current_user.id)
        sync_activity_penalties(db, "practical", prac.id)

    db.commit()
    db.refresh(prac)
    audit("practical_updated", ip=client_ip(request), actor_id=current_user.id,
          actor_role=current_user.role, target_id=prac.id)
    return main_mod._build_practical_response(prac, db, include_student_list=True)


@router.put("/practicals/{practical_id}", response_model=AcademicPracticalResponse, tags=["Academic Practicals"])
def replace_practical(
    practical_id: int, payload: AcademicPracticalUpdate, request: Request,
    db: Session = Depends(get_db), current_user: User = Depends(require_teacher),
):
    return _update_practical_impl(practical_id, payload, request, db, current_user)


@router.patch("/practicals/{practical_id}", response_model=AcademicPracticalResponse, tags=["Academic Practicals"])
def patch_practical(
    practical_id: int, payload: AcademicPracticalUpdate, request: Request,
    db: Session = Depends(get_db), current_user: User = Depends(require_teacher),
):
    return _update_practical_impl(practical_id, payload, request, db, current_user)


@router.delete("/practicals/{practical_id}", response_model=ArchiveResult, tags=["Academic Practicals"])
def archive_practical(
    practical_id: int, request: Request,
    permanent: bool = Query(False),
    db: Session = Depends(get_db), current_user: User = Depends(require_teacher),
):
    """Archive a practical (default) or permanently delete it along with its exclusive submissions and attachments."""
    prac = db.query(AcademicPractical).filter(
        AcademicPractical.id == practical_id, AcademicPractical.archived_at.is_(None)
    ).first()
    if not prac:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Academic practical not found.")
    _assert_content_authorized(db, current_user, "practical", prac)
    now = datetime.utcnow()
    if permanent:
        if db.query(Submission.id).filter(Submission.practical_id == prac.id, Submission.status.in_(ACTIVE_GRADING_STATUSES)).first() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot delete while submissions for this practical are still being graded.",
            )
        pid = prac.id
        att_bytes = db.query(func.coalesce(func.sum(func.length(AcademicPracticalStudent.attachment_content_b64)), 0)).filter(AcademicPracticalStudent.practical_id == pid).scalar() or 0
        reclaimed_bytes = _sub_payload_bytes(db, Submission.practical_id == pid) + int(att_bytes)
        sub_ids = [sid for (sid,) in db.query(Submission.id).filter(Submission.practical_id == pid).all()]
        deleted_counts = {
            "submission_results": db.query(SubmissionResult).filter(SubmissionResult.submission_id.in_(sub_ids)).delete(synchronize_session=False) if sub_ids else 0,
            "academic_practical_students": db.query(AcademicPracticalStudent).filter(AcademicPracticalStudent.practical_id == pid).delete(synchronize_session=False),
            "submissions": db.query(Submission).filter(Submission.practical_id == pid).delete(synchronize_session=False),
            "student_penalties": _delete_activity_penalties(db, "practical", pid),
            "course_activities": db.query(CourseActivity).filter(CourseActivity.activity_type == "practical", CourseActivity.activity_id == pid).delete(synchronize_session=False),
        }
        db.query(AcademicPractical).filter(AcademicPractical.id == pid).delete(synchronize_session=False)
        audit(
            "practical_permanently_deleted",
            ip=client_ip(request),
            actor_id=current_user.id,
            actor_role=current_user.role,
            target_id=pid,
            db=db,
            deleted_counts=deleted_counts,
            reclaimed_bytes=reclaimed_bytes,
        )
        db.commit()
        return ArchiveResult(
            id=pid,
            entity="practical",
            archived=False,
            archived_at=now,
            message="Practical and its exclusive student submissions/attachments permanently deleted. Shared problems preserved.",
            deleted_counts=deleted_counts,
            reclaimed_bytes=reclaimed_bytes,
            reclaimed_mb=round(reclaimed_bytes / (1024 * 1024), 3),
        )
    prac.archived_at = now
    audit("practical_archived", ip=client_ip(request), actor_id=current_user.id,
          actor_role=current_user.role, target_id=prac.id, db=db)
    db.commit()
    return ArchiveResult(
        id=prac.id, entity="practical", archived_at=now,
        message="Academic practical archived. Existing student records and grades are preserved.",
    )
