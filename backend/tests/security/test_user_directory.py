"""User directory authorization tests."""

from .conftest import auth


def test_unauthenticated_cannot_list_users(client, world):
    assert client.get("/users").status_code == 401
    assert client.get(f"/users/{world['ids']['alice']}").status_code == 401


def test_student_cannot_list_all_users(client, world):
    r = client.get("/users", headers=auth(world["ids"]["alice"]))
    assert r.status_code == 403


def test_student_cannot_view_another_students_profile(client, world):
    r = client.get(f"/users/{world['ids']['bob']}", headers=auth(world["ids"]["alice"]))
    assert r.status_code == 403
    assert world["emails"]["bob"] not in r.text


def test_student_cannot_view_teacher_profile(client, world):
    assert client.get(f"/users/{world['ids']['teacher']}", headers=auth(world["ids"]["alice"])).status_code == 403


def test_student_can_view_own_profile(client, world):
    r = client.get(f"/users/{world['ids']['alice']}", headers=auth(world["ids"]["alice"]))
    assert r.status_code == 200
    assert r.json()["email"] == world["emails"]["alice"]
    assert "password" not in r.text.lower()


def test_user_responses_never_leak_credentials(client, world):
    r = client.get("/users", headers=auth(world["ids"]["teacher"]))
    assert r.status_code == 200
    text = r.text.lower()
    assert "password" not in text and "invite" not in text


def test_teacher_can_list_students(client, world):
    r = client.get("/users", headers=auth(world["ids"]["teacher"]))
    assert r.status_code == 200
    roles = {u["role"] for u in r.json()}
    assert roles == {"student"}
    emails = {u["email"] for u in r.json()}
    assert world["emails"]["alice"] in emails and world["emails"]["bob"] in emails


def test_teacher_can_view_a_student_but_not_other_staff(client, world):
    h = auth(world["ids"]["teacher"])
    assert client.get(f"/users/{world['ids']['alice']}", headers=h).status_code == 200
    assert client.get(f"/users/{world['ids']['admin']}", headers=h).status_code == 403
    assert client.get(f"/users/{world['ids']['teacher']}", headers=h).status_code == 200  # self


def test_teacher_cannot_enumerate_staff_accounts(client, world):
    h = auth(world["ids"]["teacher"])
    assert client.get("/users?role=teacher", headers=h).status_code == 403
    assert client.get("/users?role=admin", headers=h).status_code == 403


def test_admin_can_list_everyone(client, world):
    r = client.get("/users?limit=100", headers=auth(world["ids"]["admin"]))
    assert r.status_code == 200
    assert {"student", "teacher", "admin"} <= {u["role"] for u in r.json()}


def test_unknown_user_returns_404_for_staff_403_for_students(client, world):
    assert client.get("/users/999999", headers=auth(world["ids"]["teacher"])).status_code == 404
    assert client.get("/users/999999", headers=auth(world["ids"]["alice"])).status_code == 403
