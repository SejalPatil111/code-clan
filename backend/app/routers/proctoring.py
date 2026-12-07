"""Phase 7: Server-side Coding Test Proctoring audit trail.

Security & honesty notes:
- Browser-side monitoring (visibilitychange, blur, copy/paste listeners) can be bypassed and is
  NOT foolproof proctoring. It provides an audit trail for examination review.
- `student_id` is ALWAYS taken from the authenticated user's session; clients can never record
  events against another student's account.
- Avoids collecting unnecessary personal information (no keystrokes, IP, webcam, or clipboard text).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_teacher
from app.database import get_db
from app.models import CodingTest, CodingTestStudent, ProctoringEvent, User
from app.rate_limit import SlidingWindow, too_many

router = APIRouter(tags=["Coding Test Proctoring"])

PROCTORING_DISCLAIMER = (
    "Browser-side monitoring provides a basic examination audit trail and can be bypassed. "
    "Use these logs alongside code review and test results rather than as sole proof of misconduct."
)

proctoring_window = SlidingWindow(60, 60, name="proctoring")


class ProctoringEventCreate(BaseModel):
    event_type: str = Field(..., pattern="^(tab_switch|window_blur|copy_attempt|paste_attempt|cut_attempt)$")
    detail: Optional[str] = Field(None, max_length=255)
    client_time: Optional[datetime] = None


class ProctoringEventOut(BaseModel):
    id: int
    coding_test_id: int
    attempt_id: int
    student_id: int
    student_name: Optional[str] = None
    event_type: str
    detail: Optional[str] = None
    client_time: Optional[datetime] = None
    created_at: datetime


class StudentProctoringSummary(BaseModel):
    student_id: int
    student_name: str
    student_email: str
    attempt_id: int
    attempt_status: str
    total_events: int
    counts_by_type: Dict[str, int]
    last_event_at: Optional[datetime] = None


class TestProctoringSummary(BaseModel):
    coding_test_id: int
    coding_test_title: str
    disclaimer: str = PROCTORING_DISCLAIMER
    total_events: int
    students: List[StudentProctoringSummary]
    recent_events: List[ProctoringEventOut]


class TeacherProctoringOverviewItem(BaseModel):
    coding_test_id: int
    coding_test_title: str
    total_events: int
    flagged_students: int
    counts_by_type: Dict[str, int]
    last_event_at: Optional[datetime] = None


@router.post("/coding-tests/{test_id}/proctoring/events", response_model=ProctoringEventOut, status_code=status.HTTP_201_CREATED)
def log_proctoring_event(
    test_id: int,
    payload: ProctoringEventCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Record a browser-detected integrity event for the authenticated student's active attempt."""
    import main as main_mod

    test = db.query(CodingTest).filter(CodingTest.id == test_id, CodingTest.archived_at.is_(None)).first()
    if not test:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coding test not found.")

    if not main_mod._coding_test_has_started(test):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Coding test has not started yet.")

    wait = proctoring_window.hit(f"{current_user.id}:{test_id}")
    if wait:
        raise too_many("Too many proctoring events logged.", wait)

    attempt = (
        db.query(CodingTestStudent)
        .filter(CodingTestStudent.coding_test_id == test_id, CodingTestStudent.student_id == current_user.id)
        .first()
    )
    if attempt and attempt.status in ("submitted", "completed"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Coding test attempt is already completed.")

    if not attempt:
        attempt = CodingTestStudent(
            coding_test_id=test_id,
            student_id=current_user.id,
            started_at=datetime.utcnow(),
            status="in_progress",
        )
        db.add(attempt)
        db.flush()

    ev = ProctoringEvent(
        coding_test_id=test_id,
        attempt_id=attempt.id,
        student_id=current_user.id,
        event_type=payload.event_type,
        detail=payload.detail.strip()[:255] if payload.detail else None,
        client_time=payload.client_time,
    )
    db.add(ev)
    db.commit()
    db.refresh(ev)
    return ProctoringEventOut(
        id=ev.id,
        coding_test_id=ev.coding_test_id,
        attempt_id=ev.attempt_id,
        student_id=ev.student_id,
        student_name=current_user.name,
        event_type=ev.event_type,
        detail=ev.detail,
        client_time=ev.client_time,
        created_at=ev.created_at,
    )


@router.get("/coding-tests/{test_id}/proctoring/summary", response_model=TestProctoringSummary)
def get_test_proctoring_summary(
    test_id: int,
    db: Session = Depends(get_db),
    _teacher: User = Depends(require_teacher),
):
    """Teacher/Admin only: per-student violation counts and recent audit events for a coding test."""
    test = db.query(CodingTest).filter(CodingTest.id == test_id).first()
    if not test:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coding test not found.")

    events = (
        db.query(ProctoringEvent)
        .filter(ProctoringEvent.coding_test_id == test_id)
        .order_by(desc(ProctoringEvent.created_at), desc(ProctoringEvent.id))
        .all()
    )

    student_ids = {e.student_id for e in events}
    users = {u.id: u for u in db.query(User).filter(User.id.in_(student_ids)).all()} if student_ids else {}
    attempts = {
        a.id: a for a in db.query(CodingTestStudent).filter(CodingTestStudent.coding_test_id == test_id).all()
    }

    by_student: Dict[int, dict] = {}
    for ev in events:
        entry = by_student.get(ev.student_id)
        if not entry:
            u = users.get(ev.student_id)
            att = attempts.get(ev.attempt_id)
            entry = {
                "student_id": ev.student_id,
                "student_name": u.name if u else f"User #{ev.student_id}",
                "student_email": u.email if u else "",
                "attempt_id": ev.attempt_id,
                "attempt_status": att.status if att else "in_progress",
                "total_events": 0,
                "counts_by_type": defaultdict(int),
                "last_event_at": ev.created_at,
            }
            by_student[ev.student_id] = entry
        entry["total_events"] += 1
        entry["counts_by_type"][ev.event_type] += 1

    student_rows = [
        StudentProctoringSummary(
            student_id=v["student_id"],
            student_name=v["student_name"],
            student_email=v["student_email"],
            attempt_id=v["attempt_id"],
            attempt_status=v["attempt_status"],
            total_events=v["total_events"],
            counts_by_type=dict(v["counts_by_type"]),
            last_event_at=v["last_event_at"],
        )
        for v in sorted(by_student.values(), key=lambda x: x["total_events"], reverse=True)
    ]

    recent = [
        ProctoringEventOut(
            id=e.id,
            coding_test_id=e.coding_test_id,
            attempt_id=e.attempt_id,
            student_id=e.student_id,
            student_name=users[e.student_id].name if e.student_id in users else None,
            event_type=e.event_type,
            detail=e.detail,
            client_time=e.client_time,
            created_at=e.created_at,
        )
        for e in events[:100]
    ]

    return TestProctoringSummary(
        coding_test_id=test.id,
        coding_test_title=test.title,
        total_events=len(events),
        students=student_rows,
        recent_events=recent,
    )


@router.get("/teacher/proctoring/overview", response_model=List[TeacherProctoringOverviewItem])
def teacher_proctoring_overview(
    db: Session = Depends(get_db),
    _teacher: User = Depends(require_teacher),
):
    """Teacher/Admin only: compact proctoring violation counts across coding tests."""
    events = (
        db.query(ProctoringEvent)
        .order_by(desc(ProctoringEvent.created_at), desc(ProctoringEvent.id))
        .limit(2000)
        .all()
    )
    if not events:
        return []
    test_ids = {e.coding_test_id for e in events}
    tests = {t.id: t for t in db.query(CodingTest).filter(CodingTest.id.in_(test_ids)).all()}
    grouped: Dict[int, dict] = {}
    for ev in events:
        g = grouped.get(ev.coding_test_id)
        if not g:
            t = tests.get(ev.coding_test_id)
            g = {
                "coding_test_id": ev.coding_test_id,
                "coding_test_title": t.title if t else f"Test #{ev.coding_test_id}",
                "total_events": 0,
                "students": set(),
                "counts_by_type": defaultdict(int),
                "last_event_at": ev.created_at,
            }
            grouped[ev.coding_test_id] = g
        g["total_events"] += 1
        g["students"].add(ev.student_id)
        g["counts_by_type"][ev.event_type] += 1

    return [
        TeacherProctoringOverviewItem(
            coding_test_id=v["coding_test_id"],
            coding_test_title=v["coding_test_title"],
            total_events=v["total_events"],
            flagged_students=len(v["students"]),
            counts_by_type=dict(v["counts_by_type"]),
            last_event_at=v["last_event_at"],
        )
        for v in sorted(grouped.values(), key=lambda x: x["total_events"], reverse=True)
    ]
