"""Phase 2: Teacher/Admin Edit & Soft-Delete (Archive) CRUD for Problems, Assignments,
Coding Tests, and Academic Practicals.

Every destructive operation uses soft-delete (`archived_at`) so historical student submissions,
grades, XP awards, and evaluation records are NEVER lost or cascade-deleted.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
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
    Problem,
    Submission,
    User,
)
from app.rate_limit import client_ip
from app.services.penalties import sync_activity_penalties, upsert_policy
from app.schemas import (
    AcademicPracticalResponse,
    AssignmentResponse,
    CodingTestResponse,
    ProblemResponse,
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


def _validate_date_range(start: Optional[datetime], end: Optional[datetime], start_name: str, end_name: str) -> None:
    if start is not None and end is not None:
        s = start.replace(tzinfo=None) if start.tzinfo else start
        e = end.replace(tzinfo=None) if end.tzinfo else end
        if e < s:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{end_name} must be after {start_name}.",
            )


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
    db: Session = Depends(get_db), current_user: User = Depends(require_teacher),
):
    """Soft-delete a problem. Existing student submissions and test/assignment records are preserved."""
    prob = db.query(Problem).filter(Problem.id == problem_id, Problem.archived_at.is_(None)).first()
    if not prob:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")
    now = datetime.utcnow()
    prob.archived_at = now
    db.commit()
    audit("problem_archived", ip=client_ip(request), actor_id=current_user.id,
          actor_role=current_user.role, target_id=prob.id)
    return ArchiveResult(
        id=prob.id, entity="problem", archived_at=now,
        message="Problem deleted from active question bank. Existing student submissions are preserved.",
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
    db: Session = Depends(get_db), current_user: User = Depends(require_teacher),
):
    """Soft-delete an assignment. Historical student submissions and grades remain intact."""
    asgn = db.query(Assignment).filter(Assignment.id == assignment_id, Assignment.archived_at.is_(None)).first()
    if not asgn:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found.")
    now = datetime.utcnow()
    asgn.archived_at = now
    db.commit()
    audit("assignment_archived", ip=client_ip(request), actor_id=current_user.id,
          actor_role=current_user.role, target_id=asgn.id)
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

    data = payload.model_dump(exclude_unset=True)
    new_start = data.get("start_time", test.start_time)
    new_end = data.get("end_time", test.end_time)
    _validate_date_range(new_start, new_end, "start_time", "end_time")

    has_attempts = (
        db.query(CodingTestStudent.id)
        .filter(
            CodingTestStudent.coding_test_id == test.id,
            CodingTestStudent.status != "not_started",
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
    db: Session = Depends(get_db), current_user: User = Depends(require_teacher),
):
    """Soft-delete a coding test. Existing student attempts, scores, XP, and submissions are preserved."""
    test = db.query(CodingTest).filter(CodingTest.id == test_id, CodingTest.archived_at.is_(None)).first()
    if not test:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coding test not found.")
    now = datetime.utcnow()
    test.archived_at = now
    db.commit()
    audit("coding_test_archived", ip=client_ip(request), actor_id=current_user.id,
          actor_role=current_user.role, target_id=test.id)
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
    db: Session = Depends(get_db), current_user: User = Depends(require_teacher),
):
    """Soft-delete an academic practical. Student submissions and grades are preserved."""
    prac = db.query(AcademicPractical).filter(
        AcademicPractical.id == practical_id, AcademicPractical.archived_at.is_(None)
    ).first()
    if not prac:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Academic practical not found.")
    now = datetime.utcnow()
    prac.archived_at = now
    db.commit()
    audit("practical_archived", ip=client_ip(request), actor_id=current_user.id,
          actor_role=current_user.role, target_id=prac.id)
    return ArchiveResult(
        id=prac.id, entity="practical", archived_at=now,
        message="Academic practical archived. Existing student records and grades are preserved.",
    )
