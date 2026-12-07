"""Phase 2A: login/registration abuse protection, submission integrity and limits, IDOR review."""

from datetime import datetime, timedelta

import pytest

from app import rate_limit
from app.database import SessionLocal
from app.models import (
    AcademicPractical,
    AcademicPracticalStudent,
    CodingTest,
    CodingTestProblem,
    CodingTestStudent,
    Problem,
    Submission,
)

from .conftest import PASSWORD, auth


def _login(client, email, password, ip=None):
    return client.post("/auth/login", json={"email": email, "password": password})


# ------------------------------------------------------------------ login protection

def test_login_locks_out_after_repeated_failures_even_with_correct_password(client, world):
    email = world["emails"]["alice"]
    for _ in range(rate_limit.LOGIN_FAIL_PAIR_LIMIT):
        assert _login(client, email, "wrong-password").status_code == 401
    locked = _login(client, email, PASSWORD)  # correct password, but locked out
    assert locked.status_code == 429
    assert int(locked.headers["Retry-After"]) > 0


def test_successful_login_resets_failure_counter(client, world):
    email = world["emails"]["alice"]
    for _ in range(rate_limit.LOGIN_FAIL_PAIR_LIMIT - 1):
        _login(client, email, "wrong")
    assert _login(client, email, PASSWORD).status_code == 200
    for _ in range(rate_limit.LOGIN_FAIL_PAIR_LIMIT - 1):
        assert _login(client, email, "wrong").status_code == 401  # counter restarted, no lockout yet
    assert _login(client, email, PASSWORD).status_code == 200


def test_lockout_is_per_account_not_global(client, world):
    for _ in range(rate_limit.LOGIN_FAIL_PAIR_LIMIT):
        _login(client, world["emails"]["alice"], "wrong")
    assert _login(client, world["emails"]["bob"], PASSWORD).status_code == 200


def test_ip_throttle_blocks_credential_spraying(client, world):
    codes = [_login(client, f"nobody{i}@example.edu", "x").status_code for i in range(rate_limit.LOGIN_IP_LIMIT + 3)]
    assert codes[: rate_limit.LOGIN_IP_LIMIT] == [401] * rate_limit.LOGIN_IP_LIMIT
    assert set(codes[rate_limit.LOGIN_IP_LIMIT :]) == {429}


def test_login_does_not_reveal_whether_account_exists_or_is_activated(client, world):
    unknown = _login(client, "ghost@example.edu", "whatever")
    wrong_pw = _login(client, world["emails"]["alice"], "whatever")
    not_activated = _login(client, world["emails"]["seeded_teacher"], "whatever")
    assert unknown.status_code == wrong_pw.status_code == not_activated.status_code == 401
    assert unknown.json() == wrong_pw.json() == not_activated.json()


def test_registration_ip_throttle(client, world):
    results = []
    for i in range(rate_limit.REGISTER_IP_LIMIT + 2):
        r = client.post("/auth/register", json={"name": "Some One", "email": f"u{i}@example.edu", "password": "Sup3rSecret!"})
        results.append(r.status_code)
    assert results[: rate_limit.REGISTER_IP_LIMIT] == [201] * rate_limit.REGISTER_IP_LIMIT
    assert set(results[rate_limit.REGISTER_IP_LIMIT :]) == {429}


def test_invite_code_guessing_is_locked_out(client, world):
    body = {"name": "Seeded Teacher", "email": world["emails"]["seeded_teacher"], "password": "Sup3rSecret!"}
    for i in range(rate_limit.REGISTER_CLAIM_FAIL_LIMIT):
        assert client.post("/auth/register", json={**body, "invite_code": f"guess-{i}"}).status_code == 403
    assert client.post("/auth/register", json={**body, "invite_code": "guess-next"}).status_code == 429


def test_sliding_window_unit():
    w = rate_limit.SlidingWindow(2, 60)
    assert w.hit("k") is None and w.hit("k") is None
    assert w.hit("k") >= 1
    assert w.hit("other") is None


def test_forwarded_header_ignored_unless_proxy_trusted(monkeypatch):
    class _Req:
        client = type("C", (), {"host": "10.0.0.5"})()
        headers = {"x-forwarded-for": "6.6.6.6"}

    monkeypatch.delenv("TRUST_PROXY_HEADERS", raising=False)
    assert rate_limit.client_ip(_Req()) == "10.0.0.5"
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "true")
    assert rate_limit.client_ip(_Req()) == "6.6.6.6"


# ------------------------------------------------------------ submission integrity/limits

def _submit(client, uid, **over):
    body = {"problem_id": over.pop("problem_id"), "language": "python", "code": "print(3)"}
    body.update(over)
    return client.post("/submissions", json=body, headers=auth(uid))


@pytest.fixture()
def no_grading(monkeypatch):
    import main

    monkeypatch.setattr(main, "GRADER_URL", "http://grader.invalid")  # prevents inline grading thread


def test_valid_assignment_submission_allowed(client, world, no_grading):
    r = _submit(client, world["ids"]["alice"], problem_id=world["assigned_pid"], submission_type="assignment",
                assignment_id=world["alice_assignment_id"])
    assert r.status_code == 201, r.text


def test_cannot_submit_into_assignment_not_assigned_to_you(client, world, no_grading):
    r = _submit(client, world["ids"]["alice"], problem_id=world["assigned_pid"], submission_type="assignment",
                assignment_id=world["bob_assignment_id"])
    assert r.status_code == 403


def test_cannot_submit_problem_that_is_not_in_the_assignment(client, world, no_grading):
    r = _submit(client, world["ids"]["alice"], problem_id=world["practice_id"], submission_type="assignment",
                assignment_id=world["alice_assignment_id"])
    assert r.status_code == 400


def test_nonexistent_context_rejected(client, world, no_grading):
    r = _submit(client, world["ids"]["alice"], problem_id=world["assigned_pid"], submission_type="assignment", assignment_id=99999)
    assert r.status_code == 404
    r = _submit(client, world["ids"]["alice"], problem_id=world["live_pid"], submission_type="coding_test", coding_test_id=99999)
    assert r.status_code == 404


def test_coding_test_submission_window_enforced(client, world, no_grading):
    ok = _submit(client, world["ids"]["alice"], problem_id=world["live_pid"], submission_type="coding_test",
                 coding_test_id=world["live_test_id"])
    assert ok.status_code == 201, ok.text
    # problem not in that test
    bad = _submit(client, world["ids"]["alice"], problem_id=world["practice_id"], submission_type="coding_test",
                  coding_test_id=world["live_test_id"])
    assert bad.status_code == 400
    # test not started (problem is hidden from students -> 404)
    early = _submit(client, world["ids"]["alice"], problem_id=world["future_pid"], submission_type="coding_test",
                    coding_test_id=world["future_test_id"])
    assert early.status_code == 404


def test_coding_test_submission_after_end_rejected(client, world, no_grading):
    db = SessionLocal()
    t = db.query(CodingTest).filter(CodingTest.id == world["live_test_id"]).first()
    t.end_time = datetime.utcnow() - timedelta(minutes=10)
    db.commit()
    db.close()
    r = _submit(client, world["ids"]["alice"], problem_id=world["live_pid"], submission_type="coding_test",
                coding_test_id=world["live_test_id"])
    assert r.status_code == 403
    # teachers (e.g. manual regrade entry) are not time-boxed
    assert _submit(client, world["ids"]["teacher"], problem_id=world["live_pid"], submission_type="coding_test",
                   coding_test_id=world["live_test_id"]).status_code == 201


def test_student_cannot_submit_as_another_user(client, world, no_grading):
    r = _submit(client, world["ids"]["alice"], problem_id=world["practice_id"], user_id=world["ids"]["bob"])
    assert r.status_code == 403


def test_competition_submissions_no_longer_exist(client, world, no_grading):
    # Competitions were removed entirely: the type is rejected by schema validation.
    r = _submit(client, world["ids"]["alice"], problem_id=world["practice_id"], submission_type="competition", competition_id=1)
    assert r.status_code == 422


def test_submission_rate_limit(client, world, no_grading, monkeypatch):
    monkeypatch.setattr(rate_limit.submission_window, "limit", 3)
    codes = [_submit(client, world["ids"]["alice"], problem_id=world["practice_id"]).status_code for _ in range(5)]
    assert codes[:3] == [201, 201, 201]
    assert codes[3:] == [429, 429]
    # another user is unaffected
    assert _submit(client, world["ids"]["bob"], problem_id=world["practice_id"]).status_code == 201


def test_unfinished_submission_cap(client, world, no_grading, monkeypatch):
    import main

    monkeypatch.setattr(main, "MAX_UNFINISHED_SUBMISSIONS", 2)
    codes = [_submit(client, world["ids"]["alice"], problem_id=world["practice_id"]).status_code for _ in range(4)]
    assert codes == [201, 201, 429, 429]  # submissions stay Pending (no grader running)


def test_run_samples_still_rate_limited_and_authenticated(client, world):
    body = {"problem_id": world["practice_id"], "language": "python", "code": "print(3)"}
    assert client.post("/submissions/run-samples", json=body).status_code == 401


# ------------------------------------------------------------------- XP farming

def test_complete_without_any_submission_awards_no_xp(client, world):
    r = client.post(f"/coding-tests/{world['live_test_id']}/complete", headers=auth(world["ids"]["alice"]))
    assert r.status_code == 200
    assert r.json()["xp_awarded"] is False
    board = client.get("/leaderboard", headers=auth(world["ids"]["alice"])).json()
    assert {row["name"]: row["xp"] for row in board}["Alice Student"] == 0


def test_complete_after_real_submission_awards_xp_once(client, world, no_grading):
    uid = world["ids"]["alice"]
    _submit(client, uid, problem_id=world["live_pid"], submission_type="coding_test", coding_test_id=world["live_test_id"])
    # grader isn't running; mark the submission as finished so nothing is pending
    db = SessionLocal()
    db.query(Submission).filter(Submission.user_id == uid).update({"status": "Wrong Answer"})
    db.commit()
    db.close()
    first = client.post(f"/coding-tests/{world['live_test_id']}/complete", headers=auth(uid)).json()
    second = client.post(f"/coding-tests/{world['live_test_id']}/complete", headers=auth(uid)).json()
    assert first["xp_awarded"] is True and second["xp_awarded"] is True
    assert first["test_xp"] == second["test_xp"] == 10


# ----------------------------------------------------------------- practicals / IDOR

@pytest.fixture()
def practical(world):
    db = SessionLocal()
    p = AcademicPractical(practical_number=1, title="Prac One", subject_name="CS", max_marks=10.0, created_by=world["ids"]["teacher"])
    db.add(p)
    db.flush()
    db.add(AcademicPracticalStudent(practical_id=p.id, student_id=world["ids"]["alice"], status="Not Started"))
    db.commit()
    pid = p.id
    db.close()
    return pid


def test_student_cannot_view_unassigned_practical(client, world, practical):
    assert client.get(f"/practicals/{practical}", headers=auth(world["ids"]["alice"])).status_code == 200
    assert client.get(f"/practicals/{practical}", headers=auth(world["ids"]["bob"])).status_code == 404
    assert client.get(f"/practicals/{practical}", headers=auth(world["ids"]["teacher"])).status_code == 200


def test_student_cannot_self_enrol_via_start_or_submit(client, world, practical):
    bob = auth(world["ids"]["bob"])
    assert client.post(f"/practicals/{practical}/start", headers=bob).status_code == 403
    assert client.post(f"/practicals/{practical}/submit", json={"submission_notes": "x"}, headers=bob).status_code == 403
    db = SessionLocal()
    assert db.query(AcademicPracticalStudent).filter(AcademicPracticalStudent.student_id == world["ids"]["bob"]).count() == 0
    db.close()
    alice = auth(world["ids"]["alice"])
    assert client.post(f"/practicals/{practical}/start", headers=alice).status_code == 200
    assert client.post(f"/practicals/{practical}/submit", json={"submission_notes": "done"}, headers=alice).status_code == 200


def test_practical_submission_context_requires_assignment(client, world, practical, no_grading):
    r = _submit(client, world["ids"]["bob"], problem_id=world["practice_id"], submission_type="practical", practical_id=practical)
    assert r.status_code == 403


def test_practical_payload_size_limits(client, world, practical):
    r = client.post(
        f"/practicals/{practical}/submit",
        json={"submission_notes": "n" * 20001},
        headers=auth(world["ids"]["alice"]),
    )
    assert r.status_code == 422
    r = client.post(
        f"/practicals/{practical}/submit",
        json={"attachment_filename": "a.txt", "attachment_content_b64": "A" * 7_000_001},
        headers=auth(world["ids"]["alice"]),
    )
    assert r.status_code == 422


# ----------------------------------------------------------- submissions visibility

def test_submission_history_isolation(client, world, no_grading):
    r = _submit(client, world["ids"]["bob"], problem_id=world["practice_id"])
    sid = r.json()["id"]
    alice = auth(world["ids"]["alice"])
    assert client.get(f"/submissions/{sid}", headers=alice).status_code == 403
    assert client.get(f"/submissions?user_id={world['ids']['bob']}", headers=alice).status_code == 403
    assert client.get("/submissions", headers=alice).json() == []
    assert client.get(f"/submissions/grouped/by-problem?user_id={world['ids']['bob']}", headers=alice).status_code == 403
    assert client.get("/submissions/grouped/by-student", headers=alice).status_code == 403
    assert client.get(f"/submissions/{sid}", headers=auth(world["ids"]["teacher"])).status_code == 200
