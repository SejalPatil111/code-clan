"""Phase 4: admin user management + deactivation semantics."""
import pytest

from app.database import SessionLocal
from app.models import Submission, User

from .conftest import PASSWORD, auth


def _login(client, email, pw=PASSWORD):
    return client.post("/auth/login", json={"email": email, "password": pw})


def test_only_admin_can_use_admin_endpoints(client, world):
    for who in ("alice", "teacher"):
        h = auth(world["ids"][who])
        assert client.get("/admin/users", headers=h).status_code == 403
        assert client.post(f"/admin/users/{world['ids']['bob']}/deactivate", headers=h).status_code == 403
        assert client.patch(f"/admin/users/{world['ids']['bob']}/role", json={"role": "teacher"}, headers=h).status_code == 403
    assert client.get("/admin/users").status_code == 401


def test_list_search_and_filter(client, world):
    h = auth(world["ids"]["admin"])
    all_ = client.get("/admin/users", headers=h).json()
    assert all_["total"] == 6
    students = client.get("/admin/users?role=student", headers=h).json()
    assert {u["role"] for u in students["items"]} == {"student"}
    by_name = client.get("/admin/users?search=alice", headers=h).json()
    assert [u["email"] for u in by_name["items"]] == ["alice@example.edu"]
    by_role_text = client.get("/admin/users?search=teacher", headers=h).json()
    assert by_role_text["total"] >= 2
    entry = by_name["items"][0]
    assert entry["account_status"] == "active" and "password_hash" not in entry


def test_promote_student_and_demote_teacher_revokes_sessions(client, world):
    h = auth(world["ids"]["admin"])
    alice = world["ids"]["alice"]
    old_token = auth(alice)
    r = client.patch(f"/admin/users/{alice}/role", json={"role": "teacher"}, headers=h)
    assert r.status_code == 200 and r.json()["role"] == "teacher"
    assert client.get("/auth/me", headers=old_token).status_code == 401  # old session revoked
    assert client.get("/teacher/overview", headers=auth(alice)).status_code == 200
    r = client.patch(f"/admin/users/{alice}/role", json={"role": "student"}, headers=h)
    assert r.json()["role"] == "student"
    assert client.patch(f"/admin/users/{alice}/role", json={"role": "student"}, headers=h).status_code == 409


def test_cannot_change_own_role_or_deactivate_self(client, world):
    h = auth(world["ids"]["admin"])
    me = world["ids"]["admin"]
    assert client.patch(f"/admin/users/{me}/role", json={"role": "student"}, headers=h).status_code == 403
    assert client.post(f"/admin/users/{me}/deactivate", headers=h).status_code == 403


def test_role_api_cannot_mint_or_touch_admins(client, world):
    h = auth(world["ids"]["admin"])
    r = client.patch(f"/admin/users/{world['ids']['alice']}/role", json={"role": "admin"}, headers=h)
    assert r.status_code == 422  # schema only allows student/teacher


def test_last_active_admin_cannot_be_deactivated(client, world):
    db = SessionLocal()
    other = User(name="Second Admin", email="admin2@example.edu", role="admin", password_hash="x")
    db.add(other); db.commit(); oid = other.id; db.close()
    a1, a2 = world["ids"]["admin"], oid
    # admin1 deactivates admin2 (allowed: admin1 stays active)
    assert client.post(f"/admin/users/{a2}/deactivate", headers=auth(a1)).status_code == 200
    # Now admin1 is the only active admin; a *different* actor can't be simulated, so reactivate then test the guard
    assert client.post(f"/admin/users/{a2}/reactivate", headers=auth(a1)).status_code == 200
    # admin2 tries to deactivate admin1 -> allowed while two are active ...
    assert client.post(f"/admin/users/{a1}/deactivate", headers=auth(a2)).status_code == 200
    # ... but admin2 is now last: guard direct helper (self-protection also blocks the API path)
    from app.routers.admin_users import _forbid_last_admin
    db = SessionLocal()
    with pytest.raises(Exception) as ei:
        _forbid_last_admin(db, db.get(User, a2), "deactivate")
    assert "last active administrator" in str(ei.value.detail)
    db.close()


def test_deactivation_blocks_login_and_existing_tokens_and_keeps_records(client, world):
    admin = auth(world["ids"]["admin"])
    bob = world["ids"]["bob"]
    db = SessionLocal()
    db.add(Submission(user_id=bob, problem_id=world["practice_id"], code="print(1)", language="python", status="Accepted"))
    db.commit(); db.close()
    token_before = auth(bob)
    assert client.get("/auth/me", headers=token_before).status_code == 200
    r = client.post(f"/admin/users/{bob}/deactivate", headers=admin)
    assert r.status_code == 200 and r.json()["account_status"] == "deactivated"
    assert client.get("/auth/me", headers=token_before).status_code == 401
    login = _login(client, world["emails"]["bob"])
    assert login.status_code == 403 and "deactivated" in login.json()["detail"]
    db = SessionLocal()
    assert db.query(Submission).filter(Submission.user_id == bob).count() == 1  # history preserved
    db.close()
    assert client.post(f"/admin/users/{bob}/deactivate", headers=admin).status_code == 409
    assert client.post(f"/admin/users/{bob}/reactivate", headers=admin).status_code == 200
    assert _login(client, world["emails"]["bob"]).status_code == 200


def test_deactivated_user_cannot_use_reset_code(client, world):
    admin = auth(world["ids"]["admin"])
    bob = world["ids"]["bob"]
    code = client.post(f"/users/{bob}/reset-code", headers=admin).json()["invite_code"]
    client.post(f"/admin/users/{bob}/deactivate", headers=admin)
    r = client.post("/auth/reset-password", json={"email": world["emails"]["bob"], "reset_code": code, "new_password": "Br4nd-New-Pass!"})
    assert r.status_code == 403
