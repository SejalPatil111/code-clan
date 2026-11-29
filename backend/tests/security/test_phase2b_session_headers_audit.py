"""Phase 2B: session revocation, password policy/change/reset, security headers, CORS, audit log."""

import json
import os
import subprocess
import sys

import pytest

from app.audit import audit
from app.database import SessionLocal
from app.models import AcademicPractical, AcademicPracticalStudent, User
from app.password_policy import password_problem
from app.user_admin import issue_reset_code, promote

from .conftest import BACKEND_DIR, PASSWORD, auth


# --------------------------------------------------------------- password policy

@pytest.mark.parametrize(
    "pw,kw",
    [
        ("short", {}),
        ("password123", {}),
        ("1234567890", {}),
        ("aaaaaaaa", {}),
        ("x" * 129, {}),
        ("alice@example.edu", {"email": "alice@example.edu"}),
        ("alice", {"email": "alice@example.edu"}),
        ("Alice Student", {"name": "Alice Student"}),
    ],
)
def test_weak_passwords_rejected(pw, kw):
    assert password_problem(pw, **kw) is not None


def test_registration_enforces_password_policy(client, world):
    r = client.post("/auth/register", json={"name": "Weak User", "email": "weak@example.edu", "password": "password123"})
    assert r.status_code == 422


# ---------------------------------------------------- session revocation & password change

def test_change_password_revokes_previous_tokens_and_returns_fresh_one(client, world):
    old_headers = auth(world["ids"]["alice"])
    assert client.get("/auth/me", headers=old_headers).status_code == 200

    r = client.post(
        "/auth/change-password",
        json={"current_password": PASSWORD, "new_password": "Br4ndNew$tr0ngPass!"},
        headers=old_headers,
    )
    assert r.status_code == 200, r.text
    new_headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    # Old token is immediately dead; new token works.
    assert client.get("/auth/me", headers=old_headers).status_code == 401
    assert client.get("/auth/me", headers=new_headers).status_code == 200


def test_change_password_rejects_wrong_current_or_same_or_weak(client, world):
    h = auth(world["ids"]["alice"])
    assert (
        client.post("/auth/change-password", json={"current_password": "wrong", "new_password": "Br4ndNew$tr0ngPass!"}, headers=h).status_code
        == 403
    )
    assert (
        client.post("/auth/change-password", json={"current_password": PASSWORD, "new_password": PASSWORD}, headers=h).status_code
        == 422
    )
    assert (
        client.post("/auth/change-password", json={"current_password": PASSWORD, "new_password": "password123"}, headers=h).status_code
        == 422
    )


def test_logout_all_revokes_current_session(client, world):
    h = auth(world["ids"]["alice"])
    assert client.post("/auth/logout-all", headers=h).status_code == 200
    assert client.get("/auth/me", headers=h).status_code == 401


def test_operator_promote_revokes_existing_tokens(client, world):
    h = auth(world["ids"]["bob"])
    db = SessionLocal()
    promote(db, world["emails"]["bob"], "teacher")
    db.close()
    assert client.get("/auth/me", headers=h).status_code == 401


# --------------------------------------------------------------- password reset

def test_teacher_issues_reset_code_for_student_and_student_resets(client, world):
    old_token = auth(world["ids"]["alice"])
    issued = client.post(f"/users/{world['ids']['alice']}/reset-code", headers=auth(world["ids"]["teacher"]))
    assert issued.status_code == 200, issued.text
    code = issued.json()["invite_code"]
    assert code

    r = client.post(
        "/auth/reset-password",
        json={"email": world["emails"]["alice"], "reset_code": code, "new_password": "Res3t$tr0ngPassword!"},
    )
    assert r.status_code == 200, r.text
    # Old token revoked; code is one-time; login works with new password.
    assert client.get("/auth/me", headers=old_token).status_code == 401
    assert (
        client.post(
            "/auth/reset-password",
            json={"email": world["emails"]["alice"], "reset_code": code, "new_password": "An0ther$tr0ngPassword!"},
        ).status_code
        == 403
    )
    assert client.post("/auth/login", json={"email": world["emails"]["alice"], "password": "Res3t$tr0ngPassword!"}).status_code == 200


def test_teacher_cannot_issue_reset_code_for_staff_or_unactivated_user(client, world):
    t = auth(world["ids"]["teacher"])
    assert client.post(f"/users/{world['ids']['admin']}/reset-code", headers=t).status_code == 403
    assert client.post(f"/users/{world['ids']['seeded_student']}/reset-code", headers=t).status_code == 409
    assert client.post(f"/users/{world['ids']['alice']}/reset-code", headers=auth(world["ids"]["alice"])).status_code == 403
    # Admin can issue reset code for a teacher.
    assert client.post(f"/users/{world['ids']['teacher']}/reset-code", headers=auth(world["ids"]["admin"])).status_code == 200


def test_operator_cli_reset_code_flow(client, world):
    db = SessionLocal()
    _, code = issue_reset_code(db, world["emails"]["admin"])
    db.close()
    r = client.post(
        "/auth/reset-password",
        json={"email": world["emails"]["admin"], "reset_code": code, "new_password": "Adm1nRes3t$tr0ngPass!"},
    )
    assert r.status_code == 200


# ---------------------------------------------------- security headers & CORS

def test_security_headers_present_on_api_responses(client, world):
    r = client.get("/health")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    assert "default-src 'none'" in r.headers["Content-Security-Policy"]
    assert r.headers["Cache-Control"] == "no-store"


def test_cors_does_not_allow_credentials_or_unlisted_origins(client, world):
    r = client.options(
        "/problems",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"},
    )
    assert r.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert r.headers.get("access-control-allow-credentials") != "true"

    evil = client.options(
        "/problems",
        headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in evil.headers


@pytest.mark.parametrize(
    "cors_val",
    ["", "*", "https://ok.edu,*", "http://insecure.example.com", "https://ok.edu/with/path"],
)
def test_production_rejects_bad_cors_origins(cors_val):
    env = dict(os.environ)
    env.update(
        {
            "EXECUTION_ENV": "production",
            "SECRET_KEY": "Zk3q9XvT7mLp2RwY8nBc5HdJ1sFa6UeG4oIt0VyQ",
            "GRADER_INTERNAL_TOKEN": "Mw8e2HnR5tYb7KcL1xPq9VdZ3gSa6UoF4jIi0TuE",
            "CORS_ORIGINS": cors_val,
            "PYTHONPATH": BACKEND_DIR,
        }
    )
    proc = subprocess.run(
        [sys.executable, "-c", "from app.web_security import load_cors_origins; load_cors_origins()"],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode != 0 and "RuntimeError" in proc.stderr


def test_production_accepts_https_cors_and_disables_api_docs_by_default():
    code = (
        "from app.web_security import load_cors_origins, api_docs_enabled;"
        "assert load_cors_origins() == ['https://codeclan.example.edu'];"
        "assert api_docs_enabled() is False"
    )
    env = dict(os.environ)
    env.update({"EXECUTION_ENV": "production", "CORS_ORIGINS": "https://codeclan.example.edu/", "PYTHONPATH": BACKEND_DIR})
    env.pop("ENABLE_API_DOCS", None)
    proc = subprocess.run([sys.executable, "-c", code], cwd=BACKEND_DIR, env=env, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr


# ------------------------------------------------------------------ audit log

def test_audit_logger_strips_secret_fields_and_emits_json(caplog):
    with caplog.at_level("INFO", logger="codeclan.audit"):
        audit(
            "unit_test_event",
            actor_id=7,
            actor_role="teacher",
            email="t@example.edu",
            password="MUST-NEVER-APPEAR",
            invite_code="SECRET-INVITE",
            access_token="SECRET-TOKEN",
            password_hash="SECRET-HASH",
        )
    text = "\n".join(r.getMessage() for r in caplog.records if r.name == "codeclan.audit")
    for forbidden in ("MUST-NEVER-APPEAR", "SECRET-INVITE", "SECRET-TOKEN", "SECRET-HASH"):
        assert forbidden not in text
    parsed = json.loads(text.splitlines()[-1])
    assert parsed["audit"] == "unit_test_event" and parsed["actor_id"] == 7 and parsed["email"] == "t@example.edu"


def test_practical_evaluation_emits_audit_event(client, world, caplog):
    db = SessionLocal()
    p = AcademicPractical(practical_number=2, title="P2", subject_name="CS", max_marks=10.0, created_by=world["ids"]["teacher"])
    db.add(p)
    db.flush()
    db.add(AcademicPracticalStudent(practical_id=p.id, student_id=world["ids"]["alice"], status="Submitted"))
    db.commit()
    pid = p.id
    db.close()

    with caplog.at_level("INFO", logger="codeclan.audit"):
        r = client.post(
            f"/practicals/{pid}/students/{world['ids']['alice']}/evaluate",
            json={"status": "Evaluated", "marks_obtained": 9.5, "teacher_feedback": "Good"},
            headers=auth(world["ids"]["teacher"]),
        )
    assert r.status_code == 200
    events = [json.loads(rec.getMessage()) for rec in caplog.records if rec.name == "codeclan.audit"]
    assert any(e.get("audit") == "practical_evaluated" and e.get("marks") == 9.5 for e in events)
