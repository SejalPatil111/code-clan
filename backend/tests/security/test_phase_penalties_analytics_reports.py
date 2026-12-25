"""Comprehensive functional & security tests for:
- Phase 1: Deadline-Based Penalty & Negative Marking System
- Phase 2: Student Performance Analytics
- Phase 3: Teacher & Class Performance Analytics
- Phase 4: Report Export (Excel .xlsx, CSV .csv, PDF .pdf, Word .docx)
"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta
import io

from docx import Document
from openpyxl import load_workbook

from app.auth import create_access_token
from app.database import SessionLocal
from app.models import (
    AcademicPractical,
    AcademicPracticalStudent,
    Assignment,
    AssignmentProblem,
    AssignmentStudent,
    CodingTest,
    CodingTestProblem,
    Problem,
    StudentPenalty,
    Submission,
)
from app.services.penalties import compute_penalty_math, upsert_policy, sync_all_overdue_penalties


from tests.security.conftest import auth as _auth


# =========================================================
# PHASE 1: PENALTY MATH, ENFORCEMENT, EXCUSES & RBAC
# =========================================================

def test_penalty_math_grace_late_cap_and_missed(world):
    db = SessionLocal()
    try:
        pol = upsert_policy(
            db,
            "assignment",
            999,
            {
                "enabled": True,
                "grace_minutes": 30,
                "penalty_percent": 5.0,
                "period_hours": 24.0,
                "max_penalty_percent": 25.0,
                "xp_penalty_per_period": 2,
                "max_xp_penalty": 6,
                "missed_xp_penalty": 5,
                "allow_late_submission": True,
            },
        )
        dl = datetime(2026, 6, 1, 12, 0, 0)

        # On-time
        r_on = compute_penalty_math(
            policy=pol, deadline=dl, submitted_at=dl - timedelta(minutes=5),
            original_marks=20.0, max_marks=20.0, is_missed=False,
        )
        assert r_on["status"] == "on_time" and r_on["penalty_marks"] == 0.0 and r_on["final_marks"] == 20.0

        # Inside grace period (25 min late <= 30 min grace)
        r_grace = compute_penalty_math(
            policy=pol, deadline=dl, submitted_at=dl + timedelta(minutes=25),
            original_marks=20.0, max_marks=20.0, is_missed=False,
        )
        assert r_grace["status"] == "on_time" and r_grace["penalty_marks"] == 0.0

        # 2 hours past grace -> 1 period (5%)
        r_1p = compute_penalty_math(
            policy=pol, deadline=dl, submitted_at=dl + timedelta(hours=2),
            original_marks=20.0, max_marks=20.0, is_missed=False,
        )
        assert r_1p["status"] == "late"
        assert r_1p["periods_late"] == 1
        assert r_1p["penalty_percent"] == 5.0
        assert r_1p["penalty_marks"] == 1.0
        assert r_1p["final_marks"] == 19.0
        assert r_1p["xp_deduction"] == 2

        # 10 days late -> capped at 25% marks and 6 XP
        r_cap = compute_penalty_math(
            policy=pol, deadline=dl, submitted_at=dl + timedelta(days=10),
            original_marks=20.0, max_marks=20.0, is_missed=False,
        )
        assert r_cap["penalty_percent"] == 25.0
        assert r_cap["penalty_marks"] == 5.0
        assert r_cap["final_marks"] == 15.0
        assert r_cap["xp_deduction"] == 6

        # Missed deadline
        r_miss = compute_penalty_math(
            policy=pol, deadline=dl, submitted_at=None,
            original_marks=0.0, max_marks=20.0, is_missed=True,
        )
        assert r_miss["status"] == "missed"
        assert r_miss["final_marks"] == 0.0
        assert r_miss["xp_deduction"] == 5
    finally:
        db.close()


def test_assignment_late_penalty_no_duplicate_xp_and_excuse_flow(client, world):
    teacher_id = world["ids"]["teacher"]
    alice_id = world["ids"]["alice"]
    bob_id = world["ids"]["bob"]
    teacher_h = _auth(teacher_id)
    alice_h = _auth(alice_id)

    db = SessionLocal()
    try:
        prob = db.query(Problem).filter(Problem.title == "Practice Sum").first()
        # Create an assignment whose deadline was 36 hours ago with penalty enabled
        past_dl = datetime.utcnow() - timedelta(hours=36)
        asgn = Assignment(
            title="Overdue HW",
            description="Late test",
            created_by=teacher_id,
            deadline=past_dl,
        )
        db.add(asgn)
        db.flush()
        db.add(AssignmentProblem(assignment_id=asgn.id, problem_id=prob.id, marks=20.0))
        db.add(AssignmentStudent(assignment_id=asgn.id, student_id=alice_id, status="assigned"))
        db.add(AssignmentStudent(assignment_id=asgn.id, student_id=bob_id, status="assigned"))

        # Alice has a graded Accepted submission submitted 30 hours after deadline (2 periods = 10%)
        db.add(
            Submission(
                user_id=alice_id,
                problem_id=prob.id,
                code="print(3)",
                language="python",
                status="Accepted",
                score=20.0,
                passed_count=2,
                total_count=2,
                submission_type="assignment",
                assignment_id=asgn.id,
                submitted_at=past_dl + timedelta(hours=30),
                evaluated_at=past_dl + timedelta(hours=30, seconds=5),
            )
        )
        # Bob never submitted -> missed
        db.commit()
        asgn_id = asgn.id
    finally:
        db.close()

    # Teacher configures penalty policy via API
    r_pol = client.put(
        f"/activities/assignment/{asgn_id}/penalty-settings",
        headers=teacher_h,
        json={
            "enabled": True,
            "grace_minutes": 0,
            "penalty_percent": 5.0,
            "period_hours": 24.0,
            "max_penalty_percent": 25.0,
            "xp_penalty_per_period": 2,
            "max_xp_penalty": 6,
            "missed_xp_penalty": 5,
            "allow_late_submission": True,
        },
    )
    assert r_pol.status_code == 200
    assert r_pol.json()["enabled"] is True

    # Student cannot change penalty settings
    assert client.put(
        f"/activities/assignment/{asgn_id}/penalty-settings",
        headers=alice_h,
        json={"enabled": False},
    ).status_code == 403

    # Sync twice -> verify NO duplicate penalties or duplicate XP deductions
    assert client.post("/penalties/sync", headers=teacher_h).status_code == 200
    assert client.post("/penalties/sync", headers=teacher_h).status_code == 200

    r_pens = client.get(f"/activities/assignment/{asgn_id}/penalties", headers=teacher_h)
    assert r_pens.status_code == 200
    pens = r_pens.json()
    assert len(pens) == 2

    alice_pen = next(p for p in pens if p["student_id"] == alice_id)
    bob_pen = next(p for p in pens if p["student_id"] == bob_id)

    assert alice_pen["status"] == "late"
    assert alice_pen["periods_late"] == 2
    assert alice_pen["penalty_percent"] == 10.0
    assert alice_pen["original_marks"] == 20.0
    assert alice_pen["penalty_marks"] == 2.0
    assert alice_pen["final_marks"] == 18.0
    assert alice_pen["xp_deduction"] == 4

    assert bob_pen["status"] == "missed"
    assert bob_pen["final_marks"] == 0.0
    assert bob_pen["xp_deduction"] == 5

    # Alice's XP reflects 10 gross - 4 deducted = 6 XP (not double-deducted)
    ov = client.get("/student/overview", headers=alice_h).json()
    assert ov["xp"] == 6

    # Student privacy: Alice passing ?student_id=bob.id still only sees her own penalties
    r_stu_pen = client.get(f"/student/penalties?student_id={bob_id}", headers=alice_h)
    assert r_stu_pen.status_code == 200
    assert r_stu_pen.json()["student_id"] == alice_id
    assert all(it["student_id"] == alice_id for it in r_stu_pen.json()["items"])

    # Alice cannot view Bob's penalty events or excuse herself
    assert client.get(f"/penalties/{bob_pen['id']}/events", headers=alice_h).status_code == 403
    assert client.post(f"/penalties/{alice_pen['id']}/excuse", headers=alice_h, json={"reason": "please"}).status_code == 403

    # Teacher excuses Alice -> marks & XP restored!
    r_exc = client.post(
        f"/penalties/{alice_pen['id']}/excuse",
        headers=teacher_h,
        json={"reason": "Medical leave"},
    )
    assert r_exc.status_code == 200
    assert r_exc.json()["excused"] is True
    assert r_exc.json()["final_marks"] == 20.0
    assert r_exc.json()["xp_deduction"] == 0

    ov_after = client.get("/student/overview", headers=alice_h).json()
    assert ov_after["xp"] == 10

    # Penalty history contains applied + excused events
    evts = client.get(f"/penalties/{alice_pen['id']}/events", headers=alice_h).json()
    evt_types = [e["event_type"] for e in evts]
    assert "applied" in evt_types and "excused" in evt_types

    # Teacher unexcuses Alice -> penalty automatically restored
    r_unexc = client.post(f"/penalties/{alice_pen['id']}/unexcuse", headers=teacher_h)
    assert r_unexc.status_code == 200
    assert r_unexc.json()["excused"] is False
    assert r_unexc.json()["final_marks"] == 18.0


def test_strict_deadline_blocks_late_submission(client, world):
    teacher_id = world["ids"]["teacher"]
    alice_id = world["ids"]["alice"]
    alice_h = _auth(alice_id)
    db = SessionLocal()
    try:
        prob = db.query(Problem).filter(Problem.title == "Practice Sum").first()
        asgn = Assignment(
            title="Strict HW",
            description="No late allowed",
            created_by=teacher_id,
            deadline=datetime.utcnow() - timedelta(hours=2),
        )
        db.add(asgn)
        db.flush()
        db.add(AssignmentProblem(assignment_id=asgn.id, problem_id=prob.id, marks=10.0))
        db.add(AssignmentStudent(assignment_id=asgn.id, student_id=alice_id, status="assigned"))
        upsert_policy(
            db,
            "assignment",
            asgn.id,
            {"enabled": True, "allow_late_submission": False, "grace_minutes": 0},
        )
        db.commit()
        asgn_id, prob_id = asgn.id, prob.id
    finally:
        db.close()

    r = client.post(
        "/submissions",
        headers=alice_h,
        json={
            "problem_id": prob_id,
            "code": "print(3)",
            "language": "python",
            "submission_type": "assignment",
            "assignment_id": asgn_id,
        },
    )
    assert r.status_code == 403
    assert "not permitted" in r.json()["detail"].lower()


# =========================================================
# PHASES 2, 3 & 4: ANALYTICS & REPORT EXPORTS (XLSX/CSV/PDF/DOCX)
# =========================================================

def test_student_and_teacher_analytics_and_all_four_exports(client, world):
    teacher_id = world["ids"]["teacher"]
    alice_id = world["ids"]["alice"]
    teacher_h = _auth(teacher_id)
    alice_h = _auth(alice_id)

    db = SessionLocal()
    try:
        prob = db.query(Problem).filter(Problem.title == "Practice Sum").first()
        now = datetime.utcnow()
        # Seed real submissions for Alice
        db.add_all(
            [
                Submission(
                    user_id=alice_id,
                    problem_id=prob.id,
                    code="print(3)",
                    language="python",
                    status="Accepted",
                    score=10.0,
                    passed_count=2,
                    total_count=2,
                    submission_type="practice",
                    submitted_at=now - timedelta(days=2),
                    evaluated_at=now - timedelta(days=2),
                ),
                Submission(
                    user_id=alice_id,
                    problem_id=prob.id,
                    code="print(0)",
                    language="python",
                    status="Wrong Answer",
                    score=0.0,
                    passed_count=0,
                    total_count=2,
                    submission_type="practice",
                    submitted_at=now - timedelta(days=1),
                    evaluated_at=now - timedelta(days=1),
                ),
            ]
        )
        prac = AcademicPractical(
            practical_number=1,
            title="Intro Lab",
            subject_name="DSA",
            deadline=now + timedelta(days=2),
            max_marks=10.0,
            created_by=teacher_id,
        )
        db.add(prac)
        db.flush()
        db.add(
            AcademicPracticalStudent(
                practical_id=prac.id,
                student_id=alice_id,
                status="Evaluated",
                submitted_at=now - timedelta(hours=4),
                marks_obtained=9.0,
            )
        )
        db.commit()
    finally:
        db.close()

    # Phase 2: Student analytics (weekly & monthly)
    r_sa = client.get("/student/analytics/summary?period=weekly", headers=alice_h)
    assert r_sa.status_code == 200
    sa = r_sa.json()
    assert sa["summary"]["total_problems_solved"] == 1
    assert sa["summary"]["total_submissions"] == 2
    assert sa["summary"]["coding_accuracy"] == 50.0
    assert sa["summary"]["completed_practicals"] == 1
    assert len(sa["weekly_progress"]) >= 1
    assert len(sa["monthly_progress"]) >= 1
    assert len(sa["activity_heatmap"]) >= 1
    assert any(t["topic"] == "Math" for t in sa["topic_performance"])

    # Phase 3: Teacher analytics RBAC + accuracy
    assert client.get("/teacher/analytics/class", headers=alice_h).status_code == 403
    assert client.get(f"/teacher/analytics/student/{alice_id}", headers=alice_h).status_code == 403

    r_ca = client.get("/teacher/analytics/class?period=monthly", headers=teacher_h)
    assert r_ca.status_code == 200
    ca = r_ca.json()
    assert ca["summary"]["total_students"] >= 2
    assert len(ca["student_comparison"]) >= 2
    assert len(ca["xp_distribution"]) == 5

    r_tsa = client.get(f"/teacher/analytics/student/{alice_id}", headers=teacher_h)
    assert r_tsa.status_code == 200
    assert r_tsa.json()["student"]["id"] == alice_id

    # Phase 4: Report exports RBAC + real binary validation across all 4 formats & categories
    assert client.get(
        "/teacher/reports/export?category=class_records&format=xlsx",
        headers=alice_h,
    ).status_code == 403

    for cat in ("student_records", "student_report", "class_records", "class_report"):
        sid_q = f"&student_id={alice_id}" if cat.startswith("student_") else ""

        # XLSX
        rx = client.get(f"/teacher/reports/export?category={cat}&format=xlsx{sid_q}", headers=teacher_h)
        assert rx.status_code == 200
        wb = load_workbook(io.BytesIO(rx.content))
        assert wb.sheetnames[0] in ("Class Performance", "Class Overview", "Student Summary")

        # CSV
        rc = client.get(f"/teacher/reports/export?category={cat}&format=csv{sid_q}", headers=teacher_h)
        assert rc.status_code == 200
        rows = list(csv.reader(io.StringIO(rc.content.decode("utf-8-sig"))))
        assert len(rows) >= 4

        # PDF
        rp = client.get(f"/teacher/reports/export?category={cat}&format=pdf{sid_q}", headers=teacher_h)
        assert rp.status_code == 200
        assert rp.content.startswith(b"%PDF-")

        # DOCX
        rd = client.get(f"/teacher/reports/export?category={cat}&format=docx{sid_q}", headers=teacher_h)
        assert rd.status_code == 200
        doc = Document(io.BytesIO(rd.content))
        assert len(doc.paragraphs) >= 1
        assert len(doc.tables) >= 1
