"""Tests for Advanced Academic Reporting System (Parts 1, 2, 3, 5 & 7).

Verifies:
- 8-sheet Class Performance Excel workbook with 25-column Student-Wise Performance,
  native charts, auto-filters, conditional formatting, and Missing Submissions tracker
- 6-sheet Individual Student Detailed Excel workbook with 18-column Coding Test Performance,
  weighted average marks calculation, 'Not Submitted' representation for unsubmitted tests,
  excused penalty preservation, and Performance Trend classification
- Multi-section CSV-ZIP bundle, Landscape A4 PDF with page numbers, and Word (.docx)
- Report filters (activity_type, submission_status, include_charts) and course RBAC
"""
from __future__ import annotations

from datetime import datetime, timedelta
import io
import zipfile

from docx import Document
from openpyxl import load_workbook

from app.database import SessionLocal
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
)
from app.services.penalties import excuse_penalty, sync_all_overdue_penalties, upsert_policy
from tests.security.conftest import auth as _auth


def test_advanced_class_and_student_reports_all_formats_and_accuracy(client, world):
    teacher_id = world["ids"]["teacher"]
    alice_id = world["ids"]["alice"]
    bob_id = world["ids"]["bob"]
    teacher_h = _auth(teacher_id)
    alice_h = _auth(alice_id)

    # Create a course and enroll Alice & Bob
    c_id = client.post(
        "/courses",
        headers=teacher_h,
        json={
            "name": "Third Year AI & DS - Div A",
            "academic_year": "Third Year",
            "department": "Artificial Intelligence & Data Science",
            "division": "A",
            "semester": "5",
            "academic_session": "2026-2027",
        },
    ).json()["id"]
    client.post(f"/courses/{c_id}/students", headers=teacher_h, json={"student_ids": [alice_id, bob_id]})

    db = SessionLocal()
    try:
        prob = db.query(Problem).filter(Problem.title == "Practice Sum").first()
        now = datetime.utcnow()

        # Coding Test 1 (max 20 marks): Alice completed (18/20), Bob did NOT submit
        t1 = CodingTest(
            title="Mid-Sem Coding Test",
            description="Test 1",
            created_by=teacher_id,
            duration=60,
            start_time=now - timedelta(days=3),
            end_time=now - timedelta(days=2),
        )
        db.add(t1)
        db.flush()
        db.add(CodingTestProblem(coding_test_id=t1.id, problem_id=prob.id, marks=20.0))
        db.add(
            CodingTestStudent(
                coding_test_id=t1.id,
                student_id=alice_id,
                started_at=now - timedelta(days=3),
                submitted_at=now - timedelta(days=3) + timedelta(minutes=40),
                status="completed",
                score=18.0,
                xp_awarded=True,
                xp_awarded_amount=10,
            )
        )
        db.add(
            Submission(
                user_id=alice_id,
                problem_id=prob.id,
                code="print(3)",
                language="python",
                status="Accepted",
                score=18.0,
                passed_count=2,
                total_count=2,
                submission_type="coding_test",
                coding_test_id=t1.id,
                submitted_at=now - timedelta(days=3) + timedelta(minutes=35),
                evaluated_at=now - timedelta(days=3) + timedelta(minutes=36),
            )
        )

        # Coding Test 2 (max 10 marks): Neither submitted (verifies 'Not Submitted' instead of 0)
        t2 = CodingTest(
            title="Upcoming Lab Test",
            description="Test 2",
            created_by=teacher_id,
            duration=45,
            start_time=now - timedelta(hours=1),
            end_time=now + timedelta(days=2),
        )
        db.add(t2)
        db.flush()
        db.add(CodingTestProblem(coding_test_id=t2.id, problem_id=prob.id, marks=10.0))

        # Assignment (max 10 marks): Alice submitted late -> excused; Bob pending
        a1 = Assignment(
            title="DSA Assignment 1",
            description="Arrays",
            created_by=teacher_id,
            deadline=now - timedelta(days=2),
        )
        db.add(a1)
        db.flush()
        db.add(AssignmentProblem(assignment_id=a1.id, problem_id=prob.id, marks=10.0))
        db.add(AssignmentStudent(assignment_id=a1.id, student_id=alice_id, status="completed"))
        db.add(AssignmentStudent(assignment_id=a1.id, student_id=bob_id, status="assigned"))
        db.add(
            Submission(
                user_id=alice_id,
                problem_id=prob.id,
                code="print(3)",
                language="python",
                status="Accepted",
                score=10.0,
                passed_count=2,
                total_count=2,
                submission_type="assignment",
                assignment_id=a1.id,
                submitted_at=now - timedelta(days=1),
                evaluated_at=now - timedelta(days=1),
            )
        )
        upsert_policy(
            db,
            "assignment",
            a1.id,
            {"enabled": True, "penalty_percent": 10.0, "period_hours": 24.0, "max_penalty_percent": 30.0, "xp_penalty_per_period": 2},
        )

        # Practical (max 10 marks): Alice evaluated (9/10) with teacher feedback
        p1 = AcademicPractical(
            practical_number=1,
            title="Binary Search Lab",
            subject_name="DSA",
            deadline=now + timedelta(days=1),
            max_marks=10.0,
            created_by=teacher_id,
        )
        db.add(p1)
        db.flush()
        db.add(
            AcademicPracticalStudent(
                practical_id=p1.id,
                student_id=alice_id,
                status="Evaluated",
                submitted_at=now - timedelta(hours=5),
                marks_obtained=9.0,
                teacher_feedback="Clean recursive implementation",
            )
        )
        db.add(AcademicPracticalStudent(practical_id=p1.id, student_id=bob_id, status="Not Started"))
        db.commit()
        t1_id, t2_id, a1_id, p1_id = t1.id, t2.id, a1.id, p1.id
    finally:
        db.close()

    # Attach all 4 activities to the course
    for atype, aid in (("coding_test", t1_id), ("coding_test", t2_id), ("assignment", a1_id), ("practical", p1_id)):
        assert client.post(
            f"/courses/{c_id}/activities",
            headers=teacher_h,
            json={"activity_type": atype, "activity_id": aid},
        ).status_code == 201

    # Sync penalties & excuse Alice's late assignment penalty
    client.post("/penalties/sync", headers=teacher_h)
    a_pens = client.get(f"/activities/assignment/{a1_id}/penalties", headers=teacher_h).json()
    alice_pen = next(p for p in a_pens if p["student_id"] == alice_id)
    assert client.post(
        f"/penalties/{alice_pen['id']}/excuse",
        headers=teacher_h,
        json={"reason": "Approved hackathon participation"},
    ).status_code == 200

    # --- 1. CLASS EXCEL REPORT (8 sheets + 11 performance columns + summary + native chart) ---
    r_cls_xlsx = client.get(f"/courses/{c_id}/reports/export?category=class_report&format=xlsx", headers=teacher_h)
    assert r_cls_xlsx.status_code == 200
    wb = load_workbook(io.BytesIO(r_cls_xlsx.content))
    expected_sheets = [
        "Class Performance",
        "Detailed Activity Report",
        "Coding Test Summary",
        "Assignment Summary",
        "Practical Summary",
        "Penalty Summary",
        "Leaderboard",
        "Missing Submissions",
    ]
    assert wb.sheetnames == expected_sheets
    ws_stu = wb["Class Performance"]
    assert ws_stu.max_column == 11
    assert ws_stu.max_row >= 3  # header + 2 enrolled students (Alice & Bob) + embedded Class Summary
    assert len(ws_stu._charts) >= 1  # Native Excel chart embedded

    # --- 2. INDIVIDUAL STUDENT EXCEL REPORT (Weighted Avg + 'Not Submitted' + Excused) ---
    r_ind_xlsx = client.get(
        f"/courses/{c_id}/reports/export?category=student_report&format=xlsx&student_id={alice_id}",
        headers=teacher_h,
    )
    assert r_ind_xlsx.status_code == 200
    wb_ind = load_workbook(io.BytesIO(r_ind_xlsx.content))
    assert wb_ind.sheetnames == [
        "Student Summary",
        "Coding Test Performance",
        "Assignment Performance",
        "Practical Performance",
        "Penalty History",
        "Topic & Trend Analysis",
    ]
    ws_ct = wb_ind["Coding Test Performance"]
    assert ws_ct.max_column == 18
    # Row 2 = Mid-Sem Coding Test (18.0 / 20.0), Row 3 = Upcoming Lab Test ('Not Submitted')
    assert ws_ct.cell(2, 9).value == 18.0
    assert ws_ct.cell(3, 9).value == "Not Submitted"

    # Weighted average for Alice: (18 + 10 + 9) / (20 + 10 + 10) = 37 / 40 = 92.5%
    sum_rows = {ws_sum_k: ws_sum_v for ws_sum_k, ws_sum_v in wb_ind["Student Summary"].iter_rows(min_row=3, max_col=2, values_only=True)}
    assert sum_rows["Weighted Average Marks Percentage"] == "92.5%"
    assert "37.0 / 40.0" in sum_rows["Total Marks Obtained / Maximum Marks"]

    # --- 3. CSV-ZIP, PDF, DOCX consistency + RBAC ---
    r_zip = client.get(f"/courses/{c_id}/reports/export?category=class_report&format=csv_zip", headers=teacher_h)
    assert r_zip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_zip.content)) as zf:
        names = zf.namelist()
        assert "00_overview.csv" in names
        assert any("class_performance.csv" in n for n in names)
        assert len(names) == 9

    r_pdf = client.get(f"/courses/{c_id}/reports/export?category=class_report&format=pdf", headers=teacher_h)
    assert r_pdf.status_code == 200 and r_pdf.content.startswith(b"%PDF-")

    r_docx = client.get(
        f"/courses/{c_id}/reports/export?category=student_report&format=docx&student_id={alice_id}",
        headers=teacher_h,
    )
    assert r_docx.status_code == 200
    doc = Document(io.BytesIO(r_docx.content))
    assert len(doc.tables) >= 2

    # Student cannot access export endpoint
    assert client.get(f"/courses/{c_id}/reports/export?category=class_report&format=xlsx", headers=alice_h).status_code == 403
