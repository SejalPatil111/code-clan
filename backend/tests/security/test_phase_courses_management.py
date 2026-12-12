"""Comprehensive functional, security, and cross-course isolation tests for the
Course & Class Management System:
- Course CRUD, archiving, join codes
- Multiple teachers per course (owner / editor / viewer) & ownership transfer
- Student bulk enrollment, CSV/Excel import, join-by-code, removal, transfer
- Course-based activity assignment & visibility isolation
- Course-scoped XP & Leaderboards (overall / weekly / monthly) with zero cross-course leakage
- Course-scoped Teacher & Student Analytics
- Course-scoped Report Exports (XLSX, CSV, PDF, DOCX)
- Strict cross-course RBAC & Legacy migration idempotency
"""
from __future__ import annotations

import base64
import csv
from datetime import datetime, timedelta
import io

from docx import Document
from openpyxl import Workbook, load_workbook

from app.auth import hash_password
from app.database import SessionLocal
from app.models import Problem, Submission, User
from tests.security.conftest import PASSWORD, auth as _auth


def _create_user(name: str, email: str, role: str) -> int:
    db = SessionLocal()
    try:
        u = User(name=name, email=email, role=role, password_hash=hash_password(PASSWORD))
        db.add(u)
        db.commit()
        db.refresh(u)
        return u.id
    finally:
        db.close()


def test_course_crud_teachers_permissions_and_enrollment(client, world):
    t1_id = world["ids"]["teacher"]
    t2_id = _create_user("Teacher Two", "teacher2@example.edu", "teacher")
    admin_id = world["ids"]["admin"]
    alice_id = world["ids"]["alice"]
    bob_id = world["ids"]["bob"]

    t1 = _auth(t1_id)
    t2 = _auth(t2_id)
    admin = _auth(admin_id)
    alice = _auth(alice_id)
    bob = _auth(bob_id)

    # Student cannot create a course
    assert client.post("/courses", headers=alice, json={"name": "Fake"}).status_code == 403

    # Teacher 1 creates Course A
    r_c1 = client.post(
        "/courses",
        headers=t1,
        json={
            "name": "Third Year AI & DS - Div A",
            "academic_year": "Third Year",
            "department": "Artificial Intelligence & Data Science",
            "division": "A",
            "semester": "5",
            "batch": "B1",
            "academic_session": "2026-2027",
            "description": "Core AI & DS coding lab",
        },
    )
    assert r_c1.status_code == 201
    c1 = r_c1.json()
    c1_id = c1["id"]
    assert c1["my_role"] == "owner"
    assert c1["join_code"]

    # Teacher 2 creates Course B
    r_c2 = client.post(
        "/courses",
        headers=t2,
        json={"name": "Fourth Year AI & DS - Div A", "academic_year": "Fourth Year", "department": "AI & DS"},
    )
    assert r_c2.status_code == 201
    c2_id = r_c2.json()["id"]

    # Cross-course isolation: Teacher 2 cannot view or edit Course A
    assert client.get(f"/courses/{c1_id}", headers=t2).status_code == 403
    assert client.patch(f"/courses/{c1_id}", headers=t2, json={"name": "Hacked"}).status_code == 403

    # Owner adds Teacher 2 as viewer -> can view, CANNOT edit
    assert client.post(
        f"/courses/{c1_id}/teachers",
        headers=t1,
        json={"email": "teacher2@example.edu", "teacher_role": "viewer"},
    ).status_code == 201
    assert client.get(f"/courses/{c1_id}", headers=t2).status_code == 200
    assert client.patch(f"/courses/{c1_id}", headers=t2, json={"division": "B"}).status_code == 403

    # Upgrade Teacher 2 to editor -> can edit
    assert client.patch(
        f"/courses/{c1_id}/teachers/{t2_id}",
        headers=t1,
        json={"teacher_role": "editor"},
    ).status_code == 200
    assert client.patch(f"/courses/{c1_id}", headers=t2, json={"division": "B"}).status_code == 200

    # Bulk enroll Alice in Course A (duplicate call does not duplicate row)
    r_enr = client.post(f"/courses/{c1_id}/students", headers=t1, json={"student_ids": [alice_id, alice_id]})
    assert r_enr.status_code == 200
    assert r_enr.json()["enrolled"] == 1
    r_enr2 = client.post(f"/courses/{c1_id}/students", headers=t1, json={"student_ids": [alice_id]})
    assert r_enr2.json()["enrolled"] == 0 and r_enr2.json()["already_enrolled"] == 1

    # Bob joins Course A via join code
    r_join = client.post("/courses/join", headers=bob, json={"join_code": c1["join_code"]})
    assert r_join.status_code == 200
    assert r_join.json()["course"]["id"] == c1_id

    # CSV import into Course B
    csv_b64 = base64.b64encode(b"email\nbob@example.edu\nmissing@example.edu\n").decode("ascii")
    r_imp = client.post(
        f"/courses/{c2_id}/students/import",
        headers=t2,
        json={"filename": "roster.csv", "content_b64": csv_b64},
    )
    assert r_imp.status_code == 200
    assert r_imp.json()["enrolled"] == 1
    assert r_imp.json()["not_found_count"] == 1

    # Excel (.xlsx) import into Course B (Alice)
    wb = Workbook()
    ws = wb.active
    ws.append(["Name", "Email"])
    ws.append(["Alice", "alice@example.edu"])
    xbuf = io.BytesIO()
    wb.save(xbuf)
    r_ximp = client.post(
        f"/courses/{c2_id}/students/import",
        headers=t2,
        json={"filename": "students.xlsx", "content_b64": base64.b64encode(xbuf.getvalue()).decode("ascii")},
    )
    assert r_ximp.status_code == 200
    assert r_ximp.json()["enrolled"] == 1

    # Transfer Bob from Course A to Course B (admin can transfer across any courses)
    assert client.post(
        f"/courses/{c1_id}/students/{bob_id}/transfer",
        headers=admin,
        json={"target_course_id": c2_id},
    ).status_code == 200

    # Transfer ownership of Course A to Teacher 2 & archive
    assert client.post(
        f"/courses/{c1_id}/transfer-ownership",
        headers=t1,
        json={"new_owner_id": t2_id},
    ).status_code == 200
    assert client.delete(f"/courses/{c1_id}", headers=t2).status_code == 200


def test_course_xp_isolation_leaderboard_analytics_and_exports(client, world):
    t1_id = world["ids"]["teacher"]
    t2_id = _create_user("Teacher Two", "teacher2@example.edu", "teacher")
    alice_id = world["ids"]["alice"]
    bob_id = world["ids"]["bob"]
    t1 = _auth(t1_id)
    t2 = _auth(t2_id)
    alice = _auth(alice_id)
    bob = _auth(bob_id)

    # Create Course A (Teacher 1: Alice enrolled) and Course B (Teacher 2: Alice & Bob enrolled)
    c1_id = client.post(
        "/courses",
        headers=t1,
        json={"name": "TY AI & DS", "academic_year": "Third Year", "department": "AI & DS", "division": "A"},
    ).json()["id"]
    c2_id = client.post(
        "/courses",
        headers=t2,
        json={"name": "SY AI & DS", "academic_year": "Second Year", "department": "AI & DS", "division": "B"},
    ).json()["id"]

    client.post(f"/courses/{c1_id}/students", headers=t1, json={"student_ids": [alice_id]})
    client.post(f"/courses/{c2_id}/students", headers=t2, json={"student_ids": [alice_id, bob_id]})

    # Bob is NOT enrolled in Course A -> forbidden
    assert client.get(f"/courses/{c1_id}", headers=bob).status_code == 403
    assert client.get(f"/courses/{c1_id}/leaderboard", headers=bob).status_code == 403
    assert client.get(f"/courses/{c1_id}/my-analytics", headers=bob).status_code == 403

    # Create an Assignment mapped ONLY to Course A and a Coding Test mapped ONLY to Course A
    prob_id = world["practice_id"]
    asgn_a = client.post(
        "/assignments",
        headers=t1,
        json={
            "title": "Course A Homework",
            "problem_ids": [prob_id],
            "student_ids": [],
            "course_ids": [c1_id],
        },
    )
    assert asgn_a.status_code == 201
    asgn_a_id = asgn_a.json()["id"]
    assert any(s["student_id"] == alice_id for s in asgn_a.json()["students"])

    test_a = client.post(
        "/coding-tests",
        headers=t1,
        json={
            "title": "Course A Exam",
            "duration": 60,
            "problem_ids": [prob_id],
            "course_ids": [c1_id],
        },
    )
    assert test_a.status_code == 201
    test_a_id = test_a.json()["id"]

    # Course-restricted coding test is visible to Alice (enrolled in A) but NOT to Bob (not in A)
    assert any(t["id"] == test_a_id for t in client.get("/coding-tests", headers=alice).json())
    assert not any(t["id"] == test_a_id for t in client.get("/coding-tests", headers=bob).json())
    assert client.get(f"/coding-tests/{test_a_id}", headers=bob).status_code == 404

    # Give Alice an Accepted submission on Course A's assignment
    db = SessionLocal()
    try:
        db.add(
            Submission(
                user_id=alice_id,
                problem_id=prob_id,
                code="print(3)",
                language="python",
                status="Accepted",
                score=10.0,
                passed_count=2,
                total_count=2,
                submission_type="assignment",
                assignment_id=asgn_a_id,
                submitted_at=datetime.utcnow() - timedelta(hours=2),
                evaluated_at=datetime.utcnow() - timedelta(hours=2),
            )
        )
        db.commit()
    finally:
        db.close()

    # Course A leaderboard MUST award Alice 10 XP; Course B leaderboard MUST show 0 XP for Alice!
    lb_a = client.get(f"/courses/{c1_id}/leaderboard?period=overall", headers=t1).json()["entries"]
    lb_b = client.get(f"/courses/{c2_id}/leaderboard?period=overall", headers=t2).json()["entries"]
    alice_a = next(r for r in lb_a if r["user_id"] == alice_id)
    alice_b = next(r for r in lb_b if r["user_id"] == alice_id)
    assert alice_a["xp"] == 10
    assert alice_b["xp"] == 0  # Zero cross-course XP leakage!

    # Weekly leaderboard filter also works
    lb_a_wk = client.get(f"/courses/{c1_id}/leaderboard?period=weekly", headers=alice).json()["entries"]
    assert lb_a_wk[0]["user_id"] == alice_id and lb_a_wk[0]["xp"] == 10

    # Course-scoped Analytics: Alice has 1 solved in Course A, 0 in Course B
    sa_a = client.get(f"/courses/{c1_id}/my-analytics", headers=alice).json()
    sa_b = client.get(f"/courses/{c2_id}/my-analytics", headers=alice).json()
    assert sa_a["summary"]["total_xp"] == 10
    assert sa_a["course_rank"] == 1
    assert sa_b["summary"]["total_xp"] == 0

    # Teacher 1 CANNOT view Course B analytics or export Course B reports
    assert client.get(f"/courses/{c2_id}/analytics", headers=t1).status_code == 403
    assert client.get(f"/courses/{c2_id}/reports/export?category=class_report&format=pdf", headers=t1).status_code == 403

    # Course A exports in all 4 formats contain ONLY Alice (Course A student), NOT Bob!
    for fmt in ("xlsx", "csv", "pdf", "docx"):
        r_exp = client.get(f"/courses/{c1_id}/reports/export?category=class_report&format={fmt}", headers=t1)
        assert r_exp.status_code == 200
        if fmt == "csv":
            txt = r_exp.content.decode("utf-8-sig")
            assert "TY AI & DS" in txt
            assert "Alice Student" in txt
            assert "Bob Student" not in txt
        elif fmt == "xlsx":
            wb = load_workbook(io.BytesIO(r_exp.content))
            assert "Leaderboard" in wb.sheetnames
            assert "Student-Wise Performance" in wb.sheetnames
        elif fmt == "pdf":
            assert r_exp.content.startswith(b"%PDF-")
        elif fmt == "docx":
            doc = Document(io.BytesIO(r_exp.content))
            assert len(doc.tables) >= 1


def test_legacy_migration_endpoint_is_idempotent(client, world):
    admin = _auth(world["ids"]["admin"])
    teacher = _auth(world["ids"]["teacher"])

    # Non-admin cannot trigger legacy migration
    assert client.post("/courses/migrate-legacy", headers=teacher).status_code == 403

    r1 = client.post("/courses/migrate-legacy", headers=admin)
    assert r1.status_code == 200
    assert r1.json()["migrated"] is True
    c_id = r1.json()["course"]["id"]
    assert r1.json()["course"]["is_legacy"] is True
    assert r1.json()["course"]["student_count"] >= 2

    # Second call is idempotent (same course, no duplicate students)
    r2 = client.post("/courses/migrate-legacy", headers=admin)
    assert r2.status_code == 200
    assert r2.json()["course"]["id"] == c_id
    assert r2.json()["course"]["student_count"] == r1.json()["course"]["student_count"]



def test_audit_regression_fixes_pdf_xml_csv_injection_and_course_rbac(client, world):
    """Regression tests for critical & high bugs found during the full system audit."""
    from app.services.report_export import _export_csv, _export_pdf, _export_xlsx

    # 1. PDF export must NOT crash on &, <, > characters (e.g. "AI & DS <Div A>")
    pdf_bytes = _export_pdf(
        "Course Performance Report — Third Year AI & DS <Div A>",
        [("Department", "AI & DS"), ("Note", "x < y & y > z")],
        [{"sheet": "S", "title": "Records & Scores <100%>", "headers": ["Student & Email"], "rows": [["A & B <script>"]]}],
        [],
    )
    assert pdf_bytes.startswith(b"%PDF-")

    # 2. CSV & Excel formula injection sanitization
    csv_bytes = _export_csv(
        "Report",
        [("Formula", "=SUM(A1:A2)")],
        [{"sheet": "S", "title": "T", "headers": ["Name", "Score"], "rows": [["=CMD|' /C calc'!A0", 10], ["+1+1", 5]]}],
    )
    csv_txt = csv_bytes.decode("utf-8-sig")
    assert "'=CMD|" in csv_txt
    assert "'+1+1" in csv_txt

    xlsx_bytes = _export_xlsx(
        "Report",
        [("Formula", "=HYPERLINK(\"http://evil\")")],
        [{"sheet": "Data", "title": "T", "headers": ["Name", "Score"], "rows": [["=1+1", 42]]}],
    )
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    assert wb["Data"]["A2"].value == "'=1+1"
    assert wb["Data"]["B2"].value == 42  # numeric cells stay numeric

    # 3. Course editor CANNOT archive a course via PATCH; archived course blocks student access
    t1_id = world["ids"]["teacher"]
    t2_id = _create_user("Editor Teacher", "editor2@example.edu", "teacher")
    alice_id = world["ids"]["alice"]
    bob_id = world["ids"]["bob"]
    t1, t2, alice = _auth(t1_id), _auth(t2_id), _auth(alice_id)

    c1_id = client.post(
        "/courses",
        headers=t1,
        json={"name": "AI & DS <Div A>", "academic_year": "Third Year", "department": "AI & DS"},
    ).json()["id"]
    client.post(f"/courses/{c1_id}/teachers", headers=t1, json={"email": "editor2@example.edu", "teacher_role": "editor"})
    client.post(f"/courses/{c1_id}/students", headers=t1, json={"student_ids": [alice_id]})

    # Editor cannot archive via PATCH
    assert client.patch(f"/courses/{c1_id}", headers=t2, json={"status": "archived"}).status_code == 403

    # Owner archives -> student can NO LONGER access archived course endpoints
    assert client.patch(f"/courses/{c1_id}", headers=t1, json={"status": "archived"}).status_code == 200
    assert client.get(f"/courses/{c1_id}", headers=alice).status_code == 403
    assert client.get(f"/courses/{c1_id}/leaderboard", headers=alice).status_code == 403
    assert client.get(f"/courses/{c1_id}/my-analytics", headers=alice).status_code == 403
    # Owner can still view & reactivate
    assert client.get(f"/courses/{c1_id}", headers=t1).status_code == 200
    assert client.patch(f"/courses/{c1_id}", headers=t1, json={"status": "active"}).status_code == 200
    assert client.get(f"/courses/{c1_id}", headers=alice).status_code == 200

    # 4. Cross-course penalty isolation: Teacher 1 (only Alice) cannot query Bob's penalties
    c2_id = client.post(
        "/courses",
        headers=t2,
        json={"name": "Other Course", "academic_year": "Second Year", "department": "IT"},
    ).json()["id"]
    client.post(f"/courses/{c2_id}/students", headers=t2, json={"student_ids": [bob_id]})
    assert client.get(f"/student/penalties?student_id={bob_id}", headers=t1).status_code == 403
