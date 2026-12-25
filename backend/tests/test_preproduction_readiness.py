"""
Pre-Production End-to-End Verification Suite (Phases 2, 3, 4, 6, 7, 8, 10).

Covers:
  - Phase 7: Admin integration health & validation (SMTP & Gemini) without secret leakage
  - Phase 8: Clean production DB initialization (dry-run, confirmation guards, FK-ordered cleanup),
             one-time first-admin bootstrap lockout + audit log, and bulk student CSV onboarding
  - Phase 6: Academic report data & multi-format exports (XLSX, CSV, PDF, DOCX) verified against DB
  - Phase 10: LAN CORS & HSTS security rules (`ALLOW_PRIVATE_LAN_HTTP`)
"""
from __future__ import annotations

import base64
import csv
import io
import os
import sys
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

# Ensure test uses isolated SQLite DB via security conftest pattern if run standalone
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_preprod_readiness.db")
os.environ.setdefault("SECRET_KEY", "test-preprod-secret-key-at-least-32-chars-long-001")
os.environ.setdefault("GRADER_INTERNAL_TOKEN", "test-preprod-grader-token-at-least-32-chars-002")
os.environ.setdefault("EXECUTION_ENV", "development")

from app.auth import create_access_token, hash_password
from app.database import Base, get_db
from app.models import (
    AcademicPractical,
    AcademicPracticalStudent,
    Assignment,
    AssignmentProblem,
    AssignmentStudent,
    AuditLog,
    Course,
    CourseActivity,
    CourseMembership,
    Problem,
    Submission,
    TestCase,
    User,
)
from app.services.report_data import build_detailed_class_report_data, build_detailed_student_report_data
from app.services.report_export import generate_export_file
from app.user_admin import UserAdminError, bootstrap_first_admin
from app.web_security import load_cors_origins, security_headers_for
import main as main_module


@pytest.fixture()
def isolated_env(tmp_path):
    db_file = tmp_path / "preprod_test.db"
    eng = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    Base.metadata.create_all(bind=eng)

    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    main_module.app.dependency_overrides[get_db] = _override_get_db
    client = TestClient(main_module.app)
    db = TestingSessionLocal()
    try:
        yield client, db, eng
    finally:
        db.close()
        main_module.app.dependency_overrides.clear()
        eng.dispose()


def _mk_user(db, *, name: str, email: str, role: str, password: str = "StrongPass#2026"):
    u = User(name=name, email=email, role=role, password_hash=hash_password(password), is_active=True)
    db.add(u)
    db.commit()
    db.refresh(u)
    tok = create_access_token(u)
    return u, {"Authorization": f"Bearer {tok}"}


# =========================================================
# PHASE 7: INTEGRATION HEALTH & SECRET PROTECTION
# =========================================================

def test_admin_integrations_health_hides_secrets(isolated_env, monkeypatch):
    client, db, _eng = isolated_env
    _admin, admin_h = _mk_user(db, name="Admin", email="admin@dept.edu", role="admin")
    _teacher, teacher_h = _mk_user(db, name="Teacher", email="teacher@dept.edu", role="teacher")
    _student, student_h = _mk_user(db, name="Student", email="student@dept.edu", role="student")

    monkeypatch.setenv("SMTP_HOST", "smtp.dept.edu")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USER", "noreply@dept.edu")
    monkeypatch.setenv("SMTP_PASSWORD", "SUPER_SECRET_SMTP_PASS_999")
    monkeypatch.setenv("SMTP_FROM", "CodeClan <noreply@dept.edu>")
    monkeypatch.setenv("GEMINI_API_KEY", "TEST_FAKE_GEMINI_KEY_NEVER_LEAK_12345")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")

    # RBAC: non-admins forbidden
    assert client.get("/admin/integrations/health", headers=teacher_h).status_code == 403
    assert client.get("/admin/integrations/health", headers=student_h).status_code == 403

    r = client.get("/admin/integrations/health", headers=admin_h)
    assert r.status_code == 200
    body = r.json()
    raw = r.text
    assert "SUPER_SECRET_SMTP_PASS_999" not in raw
    assert "TEST_FAKE_GEMINI_KEY_NEVER_LEAK_12345" not in raw
    assert body["smtp"]["configured"] is True
    assert body["smtp"]["host"] == "smtp.dept.edu"
    assert body["smtp"]["password_configured"] is True
    assert body["gemini"]["configured"] is True
    assert body["gemini"]["model"] == "gemini-2.5-flash"


def test_integrations_test_when_unconfigured_and_graceful_fallback(isolated_env, monkeypatch):
    client, db, _eng = isolated_env
    _admin, admin_h = _mk_user(db, name="Admin", email="admin2@dept.edu", role="admin")
    monkeypatch.setenv("SMTP_HOST", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")

    r_smtp = client.post("/admin/integrations/smtp/test", json={"send_test_email": False}, headers=admin_h)
    assert r_smtp.status_code == 200
    assert r_smtp.json()["ok"] is False
    assert r_smtp.json()["status"] == "not_configured"

    r_gem = client.post("/admin/integrations/gemini/test", headers=admin_h)
    assert r_gem.status_code == 200
    assert r_gem.json()["ok"] is False
    assert r_gem.json()["status"] == "not_configured"

    # Main platform health continues working normally when Gemini & SMTP are unconfigured
    assert client.get("/health").status_code == 200


# =========================================================
# PHASE 8: FIRST-ADMIN BOOTSTRAP & CLEAN PRODUCTION INIT
# =========================================================

def test_first_admin_bootstrap_lockout_and_audit(isolated_env):
    _client, db, _eng = isolated_env

    # Wrong token rejected
    with pytest.raises(UserAdminError, match="bootstrap token"):
        bootstrap_first_admin(
            db, "Dept Admin", "hod@dept.edu", "VerySecurePass#2026",
            expected_token="one-time-tok-xyz", provided_token="wrong-token"
        )

    # Valid token succeeds
    admin = bootstrap_first_admin(
        db, "Dept Admin", "hod@dept.edu", "VerySecurePass#2026",
        expected_token="one-time-tok-xyz", provided_token="one-time-tok-xyz"
    )
    assert admin.role == "admin"
    assert admin.email == "hod@dept.edu"

    # Audit log recorded
    log = db.query(AuditLog).filter(AuditLog.action == "first_admin_bootstrapped").first()
    assert log is not None
    assert log.target_id == admin.id

    # Permanently disabled once an admin exists
    with pytest.raises(UserAdminError, match="permanently disabled"):
        bootstrap_first_admin(
            db, "Second Admin", "second@dept.edu", "VerySecurePass#2026",
            expected_token="one-time-tok-xyz", provided_token="one-time-tok-xyz"
        )


def test_clean_production_init_script_guards_and_fk_order(isolated_env, monkeypatch):
    _client, db, eng = isolated_env
    # Create an alembic_version table and sample temporary data
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL)"))
        conn.execute(text("INSERT INTO alembic_version (version_num) VALUES ('0012')"))

    u, _ = _mk_user(db, name="Temp Student", email="temp@dev.local", role="student")
    c = Course(name="Temp Dev Course", academic_year="Third Year", department="AIDS", created_by=u.id, owner_id=u.id)
    db.add(c)
    db.commit()

    import scripts.init_production_db as init_mod
    monkeypatch.setattr(init_mod, "engine", eng)
    monkeypatch.setattr(init_mod, "SessionLocal", sessionmaker(autocommit=False, autoflush=False, bind=eng))
    monkeypatch.setattr(init_mod, "upgrade_database", lambda: None)

    state = init_mod.inspect_database_state()
    assert state["data_rows_total"] >= 2
    assert state["is_clean_production_ready"] is False

    # Wrong DB name rejected
    with pytest.raises(RuntimeError, match="Database confirmation mismatch"):
        init_mod.clean_production_database(
            confirm_database="wrong_db",
            confirm_phrase=init_mod.REQUIRED_CONFIRMATION_PHRASE,
        )

    # Wrong phrase rejected
    with pytest.raises(RuntimeError, match="Confirmation phrase mismatch"):
        init_mod.clean_production_database(
            confirm_database=state["database"],
            confirm_phrase="WRONG PHRASE",
        )

    # Valid confirmation cleans all app data while preserving alembic_version
    deleted = init_mod.clean_production_database(
        confirm_database=state["database"],
        confirm_phrase=init_mod.REQUIRED_CONFIRMATION_PHRASE,
    )
    assert deleted["users"] == 1
    assert deleted["courses"] == 1

    post = init_mod.inspect_database_state()
    assert post["data_rows_total"] == 0
    assert post["table_counts"]["alembic_version"] == 1
    assert post["is_clean_production_ready"] is True
    assert db.query(AuditLog).filter(AuditLog.action == "production_database_initialized").count() == 1


# =========================================================
# PHASE 8D: BULK STUDENT ONBOARDING (PREVIEW, VALIDATION, CONFIRM)
# =========================================================

def test_bulk_student_onboarding_preview_and_confirm(isolated_env):
    client, db, _eng = isolated_env
    admin, admin_h = _mk_user(db, name="Admin", email="admin@college.edu", role="admin")
    student_u, student_h = _mk_user(db, name="Student", email="existing@college.edu", role="student")

    course = Course(
        name="TY AIDS Div A",
        academic_year="Third Year",
        department="AI & DS",
        division="A",
        batch="B1",
        created_by=admin.id,
        owner_id=admin.id,
    )
    db.add(course)
    db.commit()
    db.refresh(course)

    # Student forbidden from template & import
    assert client.get("/admin/users/bulk-import/template", headers=student_h).status_code == 403

    # Template download works for admin
    tpl = client.get("/admin/users/bulk-import/template", headers=admin_h)
    assert tpl.status_code == 200
    assert "Roll Number,Student Name,Email,Course,Academic Year,Division,Batch,Clan" in tpl.text

    csv_content = (
        "Roll Number,Student Name,Email,Course,Academic Year,Division,Batch,Clan\n"
        "101,Aarav Sharma,aarav@college.edu,TY AIDS Div A,Third Year,A,B1,TY AIDS Div A\n"
        "102,Diya Patel,diya@college.edu,TY AIDS Div A,Third Year,A,B1,TY AIDS Div A\n"
        "102,Dup Roll,duproll@college.edu,TY AIDS Div A,Third Year,A,B1,TY AIDS Div A\n"
        "103,Bad Email,not-an-email,TY AIDS Div A,Third Year,A,B1,TY AIDS Div A\n"
        "104,Existing Student,existing@college.edu,TY AIDS Div A,Third Year,A,B1,TY AIDS Div A\n"
    )
    b64 = base64.b64encode(csv_content.encode("utf-8")).decode("ascii")

    prev = client.post(
        "/admin/users/bulk-import/preview",
        json={"filename": "students.csv", "content_b64": b64},
        headers=admin_h,
    )
    assert prev.status_code == 200
    pdata = prev.json()
    assert pdata["total_rows"] == 5
    assert pdata["valid_count"] == 3  # aarav, diya, existing
    assert pdata["invalid_count"] == 2  # dup roll 102, bad email
    assert "Duplicate Roll Number" in pdata["error_report_csv"]
    assert "Invalid or missing Email" in pdata["error_report_csv"]

    # Confirm import (without SMTP send)
    conf = client.post(
        "/admin/users/bulk-import/confirm",
        json={"filename": "students.csv", "content_b64": b64, "send_invites": False},
        headers=admin_h,
    )
    assert conf.status_code == 200
    cdata = conf.json()
    assert cdata["created_count"] == 2
    assert cdata["enrolled_existing_count"] == 1
    assert cdata["skipped_invalid_count"] == 2

    # Verify newly created students have NO plaintext password, have invite hash, and have roll numbers
    aarav = db.query(User).filter(User.email == "aarav@college.edu").first()
    assert aarav is not None
    assert aarav.password_hash is None
    assert aarav.invite_token_hash is not None
    mem = db.query(CourseMembership).filter(
        CourseMembership.course_id == course.id, CourseMembership.user_id == aarav.id
    ).first()
    assert mem is not None and mem.roll_number == "101"


# =========================================================
# PHASE 6: ACADEMIC REPORTS ACCURACY & MULTI-FORMAT EXPORT
# =========================================================

def test_academic_reports_match_database_and_export_all_formats(isolated_env):
    _client, db, _eng = isolated_env
    teacher, _ = _mk_user(db, name="Prof. Rao", email="rao@college.edu", role="teacher")
    s1, _ = _mk_user(db, name="Ananya Kulkarni", email="ananya@college.edu", role="student")
    s2, _ = _mk_user(db, name="Rohan Verma", email="rohan@college.edu", role="student")

    course = Course(
        name="SY AIDS Div B",
        academic_year="Second Year",
        department="AI & DS",
        division="B",
        batch="B2",
        created_by=teacher.id,
        owner_id=teacher.id,
    )
    db.add(course)
    db.flush()
    db.add_all([
        CourseMembership(course_id=course.id, user_id=teacher.id, role="teacher", teacher_role="owner"),
        CourseMembership(course_id=course.id, user_id=s1.id, role="student", roll_number="201"),
        CourseMembership(course_id=course.id, user_id=s2.id, role="student", roll_number="202"),
    ])

    prob = Problem(title="Sum Two", description="Add two numbers", difficulty="Easy", topic="Math", max_score=10.0, created_by=teacher.id)
    db.add(prob)
    db.flush()
    db.add(CourseActivity(course_id=course.id, activity_type="problem", activity_id=prob.id, assigned_by=teacher.id))

    asgn = Assignment(title="Lab Assignment 1", description="Basics", created_by=teacher.id)
    db.add(asgn)
    db.flush()
    db.add(AssignmentProblem(assignment_id=asgn.id, problem_id=prob.id, marks=20.0))
    db.add_all([
        AssignmentStudent(assignment_id=asgn.id, student_id=s1.id, status="submitted"),
        AssignmentStudent(assignment_id=asgn.id, student_id=s2.id, status="assigned"),
    ])
    db.add(CourseActivity(course_id=course.id, activity_type="assignment", activity_id=asgn.id, assigned_by=teacher.id))

    # Ananya solves the assignment problem with full marks (20/20); Rohan has 0
    db.add(Submission(
        user_id=s1.id, problem_id=prob.id, code="print(3)", language="python",
        status="Accepted", score=20.0, passed_count=2, total_count=2,
        submission_type="assignment", assignment_id=asgn.id,
    ))
    db.commit()

    class_data = build_detailed_class_report_data(db, course_id=course.id, period="overall", generated_by=teacher)
    students_rows = class_data.get("student_rows", [])
    assert len(students_rows) == 2
    by_roll = {str(r.get("roll_number")): r for r in students_rows}
    assert set(by_roll.keys()) == {"201", "202"}
    assert by_roll["201"]["student_name"] == "Ananya Kulkarni"
    assert by_roll["202"]["student_name"] == "Rohan Verma"
    assert by_roll["201"]["avg_academic_performance"] > by_roll["202"]["avg_academic_performance"]

    # Export in all 4 supported formats: xlsx, csv, pdf, docx
    for fmt in ("xlsx", "csv", "pdf", "docx"):
        content, media_type, fname = generate_export_file(
            category="class_report", fmt=fmt, analytics_data=class_data
        )
        assert len(content) > 100
        assert fname.endswith(f".{fmt}") or fname.endswith(".zip")
        if fmt in ("xlsx", "docx"):
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                assert len(zf.namelist()) > 0
        elif fmt == "pdf":
            assert content[:4] == b"%PDF"

    # Individual student report verification
    s1_report = build_detailed_student_report_data(db, student=s1, course_id=course.id, period="overall", generated_by=teacher)
    assert s1_report["profile"]["student_name"] == "Ananya Kulkarni"
    assert s1_report["profile"]["roll_number"] == "201"


# =========================================================
# PHASE 10: PRODUCTION LAN CORS & HSTS POLICY
# =========================================================

def test_lan_cors_and_hsts_rules(monkeypatch):
    monkeypatch.setenv("EXECUTION_ENV", "production")
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "true")

    # By default, plain HTTP LAN IP is rejected in production
    monkeypatch.setenv("ALLOW_PRIVATE_LAN_HTTP", "false")
    monkeypatch.setenv("CORS_ORIGINS", "http://192.168.1.50:5173")
    with pytest.raises(RuntimeError, match="https://"):
        load_cors_origins()

    # When explicitly opted in for private LAN, RFC1918 HTTP is allowed
    monkeypatch.setenv("ALLOW_PRIVATE_LAN_HTTP", "true")
    assert load_cors_origins() == ["http://192.168.1.50:5173"]
    hdrs_lan = security_headers_for("/courses", scheme_is_https=False)
    assert "Strict-Transport-Security" not in hdrs_lan

    # Public internet HTTP is STILL rejected even with ALLOW_PRIVATE_LAN_HTTP=true
    monkeypatch.setenv("CORS_ORIGINS", "http://8.8.8.8:5173")
    with pytest.raises(RuntimeError, match="https://"):
        load_cors_origins()

    # Wildcard is ALWAYS rejected
    monkeypatch.setenv("CORS_ORIGINS", "*")
    with pytest.raises(RuntimeError, match="wildcards"):
        load_cors_origins()

    # HTTPS production emits HSTS
    monkeypatch.setenv("ALLOW_PRIVATE_LAN_HTTP", "false")
    monkeypatch.setenv("CORS_ORIGINS", "https://codeclan.college.edu")
    assert load_cors_origins() == ["https://codeclan.college.edu"]
    hdrs_https = security_headers_for("/courses", scheme_is_https=True)
    assert "Strict-Transport-Security" in hdrs_https
