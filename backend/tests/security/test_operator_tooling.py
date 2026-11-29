"""First-admin bootstrap and invite tooling (CLI logic + end-to-end with the API)."""

import pytest

from app.database import SessionLocal
from app.models import User
from app.user_admin import UserAdminError, create_admin_with_password, issue_invite, list_staff_and_pending, promote

from .conftest import PASSWORD, auth


@pytest.fixture()
def db(world):
    s = SessionLocal()
    yield s
    s.close()


def test_create_admin_then_login_and_admin_powers(client, db):
    create_admin_with_password(db, "Root Admin", "Root@Example.edu", "a-very-long-password")
    r = client.post("/auth/login", json={"email": "root@example.edu", "password": "a-very-long-password"})
    assert r.status_code == 200 and r.json()["user"]["role"] == "admin"
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.post("/users", json={"name": "Root Two", "email": "r2@example.edu", "role": "admin"}, headers=h).status_code == 201


def test_create_admin_rejects_weak_password_and_existing_email(db, world):
    with pytest.raises(UserAdminError):
        create_admin_with_password(db, "X Y", "weak@example.edu", "short")
    with pytest.raises(UserAdminError):
        create_admin_with_password(db, "X Y", world["emails"]["alice"], "a-very-long-password")
    assert db.query(User).filter(User.email == world["emails"]["alice"]).first().role == "student"


def test_issue_invite_creates_teacher_who_can_activate(client, db):
    user, code, created = issue_invite(db, "newt@example.edu", "teacher", "New Teacher")
    assert created and user.password_hash is None and user.invite_token_hash != code
    r = client.post("/auth/register", json={"name": "New Teacher", "email": "newt@example.edu", "password": "Sup3rSecret!", "invite_code": code})
    assert r.status_code == 201 and r.json()["user"]["role"] == "teacher"


def test_reinvite_preseeded_account_keeps_role(client, db, world):
    user, code, created = issue_invite(db, world["emails"]["seeded_teacher"], "teacher")
    assert not created
    r = client.post("/auth/register", json={"name": "Seeded Teacher", "email": world["emails"]["seeded_teacher"], "password": "Sup3rSecret!", "invite_code": code})
    assert r.status_code == 201 and r.json()["user"]["role"] == "teacher"


def test_invite_refuses_activated_accounts_and_role_mismatch(db, world):
    with pytest.raises(UserAdminError):
        issue_invite(db, world["emails"]["alice"], "student")
    with pytest.raises(UserAdminError):
        issue_invite(db, world["emails"]["seeded_student"], "admin")  # role mismatch, no silent escalation
    with pytest.raises(UserAdminError):
        issue_invite(db, "brandnew@example.edu", "teacher")  # name required for new accounts


def test_new_invite_invalidates_previous_code(client, db, world):
    _, old, _ = issue_invite(db, world["emails"]["seeded_student"], "student")
    _, new, _ = issue_invite(db, world["emails"]["seeded_student"], "student")
    body = {"name": "Seeded Student", "email": world["emails"]["seeded_student"], "password": "Sup3rSecret!"}
    assert client.post("/auth/register", json={**body, "invite_code": old}).status_code == 403
    assert client.post("/auth/register", json={**body, "invite_code": new}).status_code == 201


def test_promote_and_list(db, world):
    assert promote(db, world["emails"]["bob"], "teacher").role == "teacher"
    with pytest.raises(UserAdminError):
        promote(db, "nobody@example.edu", "teacher")
    issue_invite(db, "pending@example.edu", "teacher", "Pending One")
    rows = {email: status for email, _role, status in list_staff_and_pending(db)}
    assert rows["pending@example.edu"].startswith("invited")
    assert rows[world["emails"]["teacher"]] == "active"


def test_cli_end_to_end(world, monkeypatch, capsys):
    from scripts import manage_users

    monkeypatch.setenv("CODECLAN_ADMIN_PASSWORD", "cli-admin-password-123")
    assert manage_users.main(["create-admin", "--email", "cli@example.edu", "--name", "Cli Admin"]) == 0
    assert manage_users.main(["create-admin", "--email", "cli@example.edu"]) == 1  # duplicate refused
    assert manage_users.main(["invite", "--email", "cli-t@example.edu", "--name", "Cli Teacher"]) == 0
    out = capsys.readouterr().out
    assert "One-time invite code" in out
    assert "cli-admin-password-123" not in out
    assert manage_users.main(["list"]) == 0
