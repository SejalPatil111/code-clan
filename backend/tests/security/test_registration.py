"""Registration / privilege-escalation regression tests (SEC: teacher privilege escalation)."""

from datetime import datetime, timedelta

from app.database import SessionLocal
from app.models import User

from .conftest import PASSWORD, auth


def _reg(client, **over):
    body = {"name": "New Person", "email": "new@example.edu", "password": "Sup3rSecret!"}
    body.update(over)
    return client.post("/auth/register", json=body)


def _user(email):
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.email == email).first()
        return None if u is None else (u.role, u.password_hash, u.invite_token_hash)
    finally:
        db.close()


def test_student_registration_succeeds_and_can_login(client, world):
    r = _reg(client)
    assert r.status_code == 201, r.text
    assert r.json()["user"]["role"] == "student"
    login = client.post("/auth/login", json={"email": "new@example.edu", "password": "Sup3rSecret!"})
    assert login.status_code == 200


def test_explicit_student_role_is_fine(client, world):
    assert _reg(client, role="student").status_code == 201


def test_register_with_teacher_role_cannot_create_teacher(client, world):
    r = _reg(client, role="teacher")
    assert r.status_code == 403
    assert _user("new@example.edu") is None


def test_register_with_admin_role_cannot_create_admin(client, world):
    r = _reg(client, role="admin")
    assert r.status_code == 403
    assert _user("new@example.edu") is None


def test_register_role_case_variants_rejected(client, world):
    for variant in ("Teacher", "ADMIN", " teacher "):
        assert _reg(client, role=variant).status_code == 403
    assert _user("new@example.edu") is None


def test_preseeded_teacher_cannot_be_claimed_without_invite(client, world):
    r = _reg(client, email=world["emails"]["seeded_teacher"], role="student")
    assert r.status_code == 403
    role, pw, _ = _user(world["emails"]["seeded_teacher"])
    assert pw is None and role == "teacher"  # untouched


def test_preseeded_account_cannot_be_claimed_with_wrong_invite(client, world):
    r = _reg(client, email=world["emails"]["seeded_student"], invite_code="not-the-code")
    assert r.status_code == 403
    assert _user(world["emails"]["seeded_student"])[1] is None


def test_preseeded_claim_email_case_insensitive_still_blocked(client, world):
    r = _reg(client, email=world["emails"]["seeded_teacher"].upper())
    assert r.status_code == 403


def test_existing_account_with_password_cannot_be_overwritten(client, world):
    before = _user(world["emails"]["alice"])
    r = _reg(client, email=world["emails"]["alice"], password="AttackerPass1!")
    assert r.status_code == 400
    assert _user(world["emails"]["alice"]) == before
    assert client.post("/auth/login", json={"email": world["emails"]["alice"], "password": PASSWORD}).status_code == 200


def test_existing_teacher_account_continues_to_work(client, world):
    r = client.post("/auth/login", json={"email": world["emails"]["teacher"], "password": PASSWORD})
    assert r.status_code == 200
    assert r.json()["user"]["role"] == "teacher"


def test_provisioning_requires_authentication(client, world):
    r = client.post("/users", json={"name": "Evil Teacher", "email": "evil@example.edu", "role": "teacher"})
    assert r.status_code == 401


def test_student_cannot_provision_users(client, world):
    r = client.post(
        "/users",
        json={"name": "Evil Teacher", "email": "evil@example.edu", "role": "teacher"},
        headers=auth(world["ids"]["alice"]),
    )
    assert r.status_code == 403
    assert _user("evil@example.edu") is None


def test_uppercase_users_path_is_not_an_alternate_creation_route(client, world):
    r = client.post("/Users", json={"name": "Evil", "email": "evil2@example.edu", "role": "teacher"})
    assert r.status_code in (404, 405)
    assert _user("evil2@example.edu") is None


def test_admin_provisions_teacher_then_invite_activation_flow(client, world):
    h = auth(world["ids"]["admin"])
    r = client.post("/users", json={"name": "Colleague", "email": "colleague@example.edu", "role": "teacher"}, headers=h)
    assert r.status_code == 201, r.text
    body = r.json()
    code = body["invite_code"]
    assert code and body["role"] == "teacher"
    role, pw, invite_hash = _user("colleague@example.edu")
    assert pw is None and invite_hash and invite_hash != code  # only a digest is stored

    # Cannot log in before activation, and cannot be claimed without the code.
    assert client.post("/auth/login", json={"email": "colleague@example.edu", "password": "x"}).status_code == 401
    assert _reg(client, email="colleague@example.edu").status_code == 403

    # Activation with the code; role comes from provisioning (not the request).
    ok = _reg(client, email="colleague@example.edu", invite_code=code)
    assert ok.status_code == 201, ok.text
    assert ok.json()["user"]["role"] == "teacher"

    # One-time: the code cannot be replayed and the account can't be re-registered.
    again = _reg(client, email="colleague@example.edu", invite_code=code, password="AnotherPass1!")
    assert again.status_code == 400


def test_invite_cannot_escalate_role_via_request(client, world):
    h = auth(world["ids"]["teacher"])
    code = client.post("/users", json={"name": "Stu Dent", "email": "stu@example.edu", "role": "student"}, headers=h).json()["invite_code"]
    r = _reg(client, email="stu@example.edu", invite_code=code, role="teacher")
    assert r.status_code == 403  # privileged role rejected outright
    ok = _reg(client, email="stu@example.edu", invite_code=code)
    assert ok.json()["user"]["role"] == "student"


def test_expired_invite_rejected(client, world):
    h = auth(world["ids"]["teacher"])
    code = client.post("/users", json={"name": "Late Person", "email": "late@example.edu", "role": "student"}, headers=h).json()["invite_code"]
    db = SessionLocal()
    u = db.query(User).filter(User.email == "late@example.edu").first()
    u.invite_expires_at = datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    db.close()
    assert _reg(client, email="late@example.edu", invite_code=code).status_code == 403


def test_only_admin_can_create_admin_or_teacher(client, world):
    t = auth(world["ids"]["teacher"])
    a = auth(world["ids"]["admin"])
    admin_payload = {"name": "Root Two", "email": "root2@example.edu", "role": "admin"}
    teacher_payload = {"name": "Colleague Two", "email": "colleague2@example.edu", "role": "teacher"}
    assert client.post("/users", json=admin_payload, headers=t).status_code == 403
    assert client.post("/users", json=teacher_payload, headers=t).status_code == 403  # policy: admin-only
    assert _user("colleague2@example.edu") is None
    assert client.post("/users", json=admin_payload, headers=a).status_code == 201
    assert client.post("/users", json=teacher_payload, headers=a).status_code == 201


def test_duplicate_email_provisioning_is_case_insensitive(client, world):
    h = auth(world["ids"]["teacher"])
    r = client.post("/users", json={"name": "Dupe Alice", "email": world["emails"]["alice"].upper(), "role": "student"}, headers=h)
    assert r.status_code == 400


def test_admin_reissues_invite_for_preseeded_teacher(client, world):
    h = auth(world["ids"]["admin"])
    # Policy: teachers cannot invite/re-invite teacher or admin accounts.
    denied = client.post(f"/users/{world['ids']['seeded_teacher']}/invite", headers=auth(world["ids"]["teacher"]))
    assert denied.status_code == 403
    r = client.post(f"/users/{world['ids']['seeded_teacher']}/invite", headers=h)
    assert r.status_code == 200
    code = r.json()["invite_code"]
    ok = _reg(client, email=world["emails"]["seeded_teacher"], invite_code=code)
    assert ok.status_code == 201 and ok.json()["user"]["role"] == "teacher"


def test_invite_endpoint_refuses_activated_accounts_and_students(client, world):
    assert client.post(f"/users/{world['ids']['alice']}/invite", headers=auth(world["ids"]["teacher"])).status_code == 409
    assert client.post(f"/users/{world['ids']['seeded_student']}/invite", headers=auth(world["ids"]["alice"])).status_code == 403
    assert client.post(f"/users/{world['ids']['seeded_student']}/invite").status_code == 401


def test_users_cannot_modify_their_own_role(client, world):
    h = auth(world["ids"]["alice"])
    uid = world["ids"]["alice"]
    for method in ("put", "patch"):
        r = getattr(client, method)(f"/users/{uid}", json={"role": "teacher"}, headers=h)
        assert r.status_code in (404, 405)
    assert _user(world["emails"]["alice"])[0] == "student"
