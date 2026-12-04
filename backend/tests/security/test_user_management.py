"""Users & Invites management directory + admin-only staff provisioning policy."""

from datetime import datetime, timedelta

from app.database import SessionLocal
from app.models import User

from .conftest import auth


def _by_email(rows):
    return {r["email"]: r for r in rows}


def test_management_requires_staff(client, world):
    assert client.get("/users/management").status_code == 401
    assert client.get("/users/management", headers=auth(world["ids"]["alice"])).status_code == 403


def test_admin_sees_everyone_with_status(client, world):
    r = client.get("/users/management", headers=auth(world["ids"]["admin"]))
    assert r.status_code == 200, r.text
    rows = _by_email(r.json())
    assert rows[world["emails"]["alice"]]["status"] == "active"
    assert rows[world["emails"]["seeded_teacher"]]["status"] == "not_invited"
    assert rows[world["emails"]["teacher"]]["role"] == "teacher"
    assert rows[world["emails"]["admin"]]["role"] == "admin"


def test_status_transitions_invited_expired_reset_pending(client, world):
    admin = auth(world["ids"]["admin"])
    client.post(f"/users/{world['ids']['seeded_teacher']}/invite", headers=admin)
    rows = _by_email(client.get("/users/management", headers=admin).json())
    assert rows[world["emails"]["seeded_teacher"]]["status"] == "invited"
    assert rows[world["emails"]["seeded_teacher"]]["invite_expires_at"]

    db = SessionLocal()
    u = db.query(User).filter(User.id == world["ids"]["seeded_teacher"]).first()
    u.invite_expires_at = datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    db.close()
    rows = _by_email(client.get("/users/management", headers=admin).json())
    assert rows[world["emails"]["seeded_teacher"]]["status"] == "invite_expired"

    # re-issue fixes it
    assert client.post(f"/users/{world['ids']['seeded_teacher']}/invite", headers=admin).status_code == 200
    rows = _by_email(client.get("/users/management", headers=admin).json())
    assert rows[world["emails"]["seeded_teacher"]]["status"] == "invited"

    # reset code on an active account => active + reset_pending
    client.post(f"/users/{world['ids']['alice']}/reset-code", headers=admin)
    rows = _by_email(client.get("/users/management", headers=admin).json())
    assert rows[world["emails"]["alice"]]["status"] == "active" and rows[world["emails"]["alice"]]["reset_pending"] is True


def test_teacher_only_manages_students(client, world):
    t = auth(world["ids"]["teacher"])
    rows = client.get("/users/management", headers=t).json()
    assert {r["role"] for r in rows} == {"student"}
    assert client.get("/users/management?role=teacher", headers=t).status_code == 403
    assert client.get("/users/management?role=admin", headers=t).status_code == 403


def test_filters_and_search(client, world):
    admin = auth(world["ids"]["admin"])
    only_teachers = client.get("/users/management?role=teacher", headers=admin).json()
    assert {r["role"] for r in only_teachers} == {"teacher"}
    not_invited = client.get("/users/management?status=not_invited", headers=admin).json()
    assert world["emails"]["seeded_student"] in {r["email"] for r in not_invited}
    found = client.get("/users/management?search=alice", headers=admin).json()
    assert [r["email"] for r in found] == [world["emails"]["alice"]]
    assert client.get("/users/management?status=bogus", headers=admin).status_code == 422


def test_management_never_leaks_secrets(client, world):
    admin = auth(world["ids"]["admin"])
    client.post(f"/users/{world['ids']['seeded_teacher']}/invite", headers=admin)
    text = client.get("/users/management", headers=admin).text.lower()
    assert "password_hash" not in text and "invite_token" not in text and "pbkdf2" not in text


def test_teacher_can_provision_and_reinvite_students_but_not_staff(client, world):
    t = auth(world["ids"]["teacher"])
    ok = client.post("/users", json={"name": "New Student", "email": "newstu@example.edu", "role": "student"}, headers=t)
    assert ok.status_code == 201 and ok.json()["invite_code"]
    assert client.post(f"/users/{world['ids']['seeded_student']}/invite", headers=t).status_code == 200
    assert client.post(f"/users/{world['ids']['seeded_teacher']}/invite", headers=t).status_code == 403
    assert client.post(f"/users/{world['ids']['admin']}/reset-code", headers=t).status_code == 403
