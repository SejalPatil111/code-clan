"""API authorization / data-filtering regression tests (SEC-001 and related)."""

import pytest

from .conftest import auth

PROTECTED_GETS = [
    "/problems",
    "/problems/{practice_id}",
    "/assignments",
    "/assignments/{alice_assignment_id}",
    "/coding-tests",
    "/coding-tests/{live_test_id}",
    "/leaderboard",
    "/execution/security-status",
    "/execution/metrics",
    "/environments",
]


def _fmt(path, world):
    return path.format(**world)


@pytest.mark.parametrize("path", PROTECTED_GETS)
def test_unauthenticated_requests_get_401(client, world, path):
    assert client.get(_fmt(path, world)).status_code == 401


@pytest.mark.parametrize("path", PROTECTED_GETS)
def test_garbage_token_gets_401(client, world, path):
    r = client.get(_fmt(path, world), headers={"Authorization": "Bearer not.a.token"})
    assert r.status_code == 401


def test_public_endpoints_remain_public_and_minimal(client, world):
    assert client.get("/").status_code == 200
    h = client.get("/health")
    assert h.status_code == 200 and set(h.json()) == {"status", "database"}


@pytest.mark.parametrize("path", ["/execution/security-status", "/execution/metrics"])
def test_students_cannot_access_teacher_only_endpoints(client, world, path):
    assert client.get(path, headers=auth(world["ids"]["alice"])).status_code == 403


@pytest.mark.parametrize("path", ["/execution/security-status", "/execution/metrics"])
def test_teachers_can_access_execution_endpoints(client, world, path):
    r = client.get(path, headers=auth(world["ids"]["teacher"]))
    assert r.status_code == 200


def test_security_status_does_not_leak_internal_error_details(client, world, monkeypatch):
    import main

    monkeypatch.setattr(main, "GRADER_URL", "http://127.0.0.1:1")  # unreachable
    r = client.get("/execution/security-status", headers=auth(world["ids"]["teacher"]))
    assert r.status_code == 200
    assert "127.0.0.1" not in r.text and "Errno" not in r.text and "refused" not in r.text.lower()


def test_environments_available_to_students_when_authenticated(client, world):
    assert client.get("/environments", headers=auth(world["ids"]["alice"])).status_code == 200


# ---------------------------------------------------------------- assignments

def test_student_only_sees_own_assignments(client, world):
    r = client.get("/assignments", headers=auth(world["ids"]["alice"]))
    assert r.status_code == 200
    assert [a["id"] for a in r.json()] == [world["alice_assignment_id"]]


def test_student_id_manipulation_does_not_expose_other_students(client, world):
    h = auth(world["ids"]["alice"])
    r = client.get(f"/assignments?student_id={world['ids']['bob']}", headers=h)
    assert r.status_code == 200
    assert [a["id"] for a in r.json()] == [world["alice_assignment_id"]]
    assert "Bob HW" not in r.text


def test_student_cannot_fetch_other_students_assignment(client, world):
    h = auth(world["ids"]["alice"])
    assert client.get(f"/assignments/{world['bob_assignment_id']}", headers=h).status_code == 404
    assert (
        client.get(f"/assignments/{world['bob_assignment_id']}?student_id={world['ids']['bob']}", headers=h).status_code
        == 404
    )


def test_student_assignment_hides_classmate_emails_and_uses_own_progress(client, world):
    h = auth(world["ids"]["alice"])
    r = client.get(f"/assignments/{world['alice_assignment_id']}?student_id={world['ids']['bob']}", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["students"] == []
    assert world["emails"]["alice"] not in r.text and world["emails"]["bob"] not in r.text
    assert body["my_status"] is not None  # computed for alice herself


def test_teacher_sees_all_assignments_with_roster(client, world):
    h = auth(world["ids"]["teacher"])
    r = client.get("/assignments", headers=h)
    assert r.status_code == 200 and len(r.json()) == 2
    one = client.get(f"/assignments/{world['alice_assignment_id']}", headers=h).json()
    assert [s["email"] for s in one["students"]] == [world["emails"]["alice"]]
    filt = client.get(f"/assignments?student_id={world['ids']['bob']}", headers=h).json()
    assert [a["id"] for a in filt] == [world["bob_assignment_id"]]


# --------------------------------------------------------------- coding tests

def test_student_coding_test_progress_is_their_own(client, world):
    h = auth(world["ids"]["alice"])
    r = client.get(f"/coding-tests?student_id={world['ids']['bob']}", headers=h)
    assert r.status_code == 200
    # my_status is populated for the *caller* regardless of the supplied student_id
    assert all(t["my_status"] == "not_started" for t in r.json())
    one = client.get(f"/coding-tests/{world['live_test_id']}?student_id={world['ids']['bob']}", headers=h)
    assert one.status_code == 200 and one.json()["my_status"] == "not_started"


def test_student_cannot_complete_test_for_someone_else(client, world):
    r = client.post(
        f"/coding-tests/{world['live_test_id']}/complete?student_id={world['ids']['bob']}",
        headers=auth(world["ids"]["alice"]),
    )
    assert r.status_code == 403


def test_coding_test_questions_hidden_before_start_time(client, world):
    h = auth(world["ids"]["alice"])
    t = client.get(f"/coding-tests/{world['future_test_id']}", headers=h).json()
    assert t["problems"] == []
    assert "Secret Future Question" not in client.get("/coding-tests", headers=h).text
    live = client.get(f"/coding-tests/{world['live_test_id']}", headers=h).json()
    assert [p["title"] for p in live["problems"]] == ["Live Question"]


def test_teacher_sees_future_test_questions(client, world):
    t = client.get(f"/coding-tests/{world['future_test_id']}", headers=auth(world["ids"]["teacher"])).json()
    assert [p["title"] for p in t["problems"]] == ["Secret Future Question"]


# ------------------------------------------------------------------- problems

def test_problem_details_hidden_before_test_start(client, world):
    h = auth(world["ids"]["alice"])
    assert client.get(f"/problems/{world['future_pid']}", headers=h).status_code == 404
    listing = client.get("/problems", headers=h)
    assert listing.status_code == 200
    titles = {p["title"] for p in listing.json()}
    assert "Secret Future Question" not in titles and "FUTURE-DESC" not in listing.text
    assert {"Practice Sum", "Live Question", "Assigned To Alice"} <= titles
    assert client.get(f"/problems/{world['future_pid']}/datasets", headers=h).status_code == 404


def test_teacher_can_see_all_problems_including_future(client, world):
    h = auth(world["ids"]["teacher"])
    assert client.get(f"/problems/{world['future_pid']}", headers=h).status_code == 200
    assert "Secret Future Question" in {p["title"] for p in client.get("/problems", headers=h).json()}


def test_hidden_test_cases_never_exposed_to_students(client, world):
    h = auth(world["ids"]["alice"])
    r = client.get(f"/problems/{world['practice_id']}", headers=h)
    assert r.status_code == 200
    assert "HIDDEN-IN" not in r.text and "HIDDEN-OUT" not in r.text
    assert r.json()["hidden_test_count"] == 1
    assert "HIDDEN-IN" not in client.get("/problems", headers=h).text
    assert client.get(f"/problems/{world['practice_id']}/test-cases", headers=h).status_code == 403
    teacher_view = client.get(f"/problems/{world['practice_id']}/test-cases", headers=auth(world["ids"]["teacher"]))
    assert "HIDDEN-IN" in teacher_view.text


def test_samples_and_submissions_blocked_for_not_yet_started_test_problem(client, world):
    h = auth(world["ids"]["alice"])
    body = {"problem_id": world["future_pid"], "language": "python", "code": "print(3)"}
    assert client.post("/submissions/run-samples", json=body, headers=h).status_code == 404
    assert client.post("/submissions", json=body, headers=h).status_code == 404


# ---------------------------------------------------------------- leaderboard

def test_leaderboard_hides_emails_from_students_but_keeps_ranking(client, world):
    r = client.get("/leaderboard", headers=auth(world["ids"]["alice"]))
    assert r.status_code == 200
    rows = r.json()
    assert {row["name"] for row in rows} == {"Alice Student", "Bob Student", "Seeded Student"}
    assert all(row["email"] is None for row in rows)
    assert "@example.edu" not in r.text
    assert [row["rank"] for row in rows] == list(range(1, len(rows) + 1))


def test_leaderboard_shows_emails_to_teachers(client, world):
    rows = client.get("/leaderboard", headers=auth(world["ids"]["teacher"])).json()
    assert all(row["email"] for row in rows)


# ------------------------------------------------------ teacher-only management

@pytest.mark.parametrize(
    "method,path,body",
    [
        ("post", "/problems", {"title": "T", "description": "D", "difficulty": "Easy", "topic": "x"}),
        ("post", "/assignments", {"title": "A", "description": "d", "problem_ids": [], "student_ids": []}),
        ("post", "/coding-tests", {"title": "C", "description": "d", "duration": 30, "problem_ids": []}),
        ("get", "/teacher/overview", None),
        ("get", "/teacher/students", None),
    ],
)
def test_student_cannot_use_teacher_management_endpoints(client, world, method, path, body):
    r = getattr(client, method)(path, headers=auth(world["ids"]["alice"]), **({"json": body} if body else {}))
    assert r.status_code == 403
    r2 = getattr(client, method)(path, **({"json": body} if body else {}))
    assert r2.status_code == 401
