"""
Fixtures for the Phase 1 security regression suite.

These tests run fully offline against an isolated throw-away SQLite database - they never touch
the real MySQL database, the grader, or Docker. Run from the `backend/` directory:

    python -m pytest tests/security -v
"""

import os
import sys
import tempfile
from datetime import datetime, timedelta

import pytest

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

_TMP_DIR = tempfile.mkdtemp(prefix="codeclan-sec-tests-")

# Must be set BEFORE importing the application (database.py reads env at import time).
os.environ["DATABASE_URL"] = f"sqlite:///{os.path.join(_TMP_DIR, 'test.db').replace(os.sep, '/')}"
os.environ["SQL_ECHO"] = "false"
os.environ["EXECUTION_ENV"] = "development"
os.environ.pop("APP_ENV", None)
os.environ["SECRET_KEY"] = "test-only-user-token-signing-key-0123456789-abcdef"
os.environ["GRADER_INTERNAL_TOKEN"] = "test-only-grader-rpc-token-9876543210-fedcba"
os.environ["GRADER_URL"] = ""
os.environ["INLINE_GRADING_FALLBACK"] = "false"

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from app.auth import create_access_token, hash_password  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.models import (  # noqa: E402
    Assignment,
    AssignmentProblem,
    AssignmentStudent,
    CodingTest,
    CodingTestProblem,
    Problem,
    TestCase,
    User,
)

PASSWORD = "Passw0rd!test"


def _mk_user(db, name, email, role, password=PASSWORD):
    u = User(name=name, email=email, role=role, password_hash=hash_password(password) if password else None)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    from app import rate_limit

    rate_limit.reset_all()
    yield
    rate_limit.reset_all()


@pytest.fixture(scope="session")
def client():
    with TestClient(main.app) as c:
        yield c


@pytest.fixture()
def world(client):
    """Fresh, deterministic dataset for every test."""
    from app.database import Base, engine

    # Clear cookies on the session-scoped TestClient so HttpOnly session cookies
    # set by login/register in one test never leak into subsequent unauthenticated tests.
    client.cookies.clear()

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    w = {}
    w["teacher"] = _mk_user(db, "Teacher One", "teacher1@example.edu", "teacher")
    w["admin"] = _mk_user(db, "Admin One", "admin1@example.edu", "admin")
    w["alice"] = _mk_user(db, "Alice Student", "alice@example.edu", "student")
    w["bob"] = _mk_user(db, "Bob Student", "bob@example.edu", "student")
    # Pre-seeded account with NO password (legacy / pre-provisioned teacher).
    w["seeded_teacher"] = _mk_user(db, "Seeded Teacher", "seeded@example.edu", "teacher", password=None)
    w["seeded_student"] = _mk_user(db, "Seeded Student", "seededstu@example.edu", "student", password=None)

    # Problems: one practice problem, one belongs only to a FUTURE coding test, one to a STARTED test.
    practice = Problem(title="Practice Sum", description="Add numbers", difficulty="Easy", topic="Math", created_by=w["teacher"].id)
    future_p = Problem(title="Secret Future Question", description="FUTURE-DESC", difficulty="Hard", topic="Graphs", created_by=w["teacher"].id)
    live_p = Problem(title="Live Question", description="LIVE-DESC", difficulty="Medium", topic="DP", created_by=w["teacher"].id)
    assigned_p = Problem(title="Assigned To Alice", description="ASSIGNED-DESC", difficulty="Easy", topic="Arrays", created_by=w["teacher"].id)
    db.add_all([practice, future_p, live_p, assigned_p])
    db.flush()
    for p in (practice, future_p, live_p, assigned_p):
        db.add(TestCase(problem_id=p.id, input="1 2", expected_output="3", is_hidden=False))
        db.add(TestCase(problem_id=p.id, input="HIDDEN-IN", expected_output="HIDDEN-OUT", is_hidden=True))

    now = datetime.utcnow()
    future_test = CodingTest(title="Future Test", description="d", created_by=w["teacher"].id, duration=60,
                             start_time=now + timedelta(days=2), end_time=now + timedelta(days=2, hours=1))
    live_test = CodingTest(title="Live Test", description="d", created_by=w["teacher"].id, duration=60,
                           start_time=now - timedelta(hours=1), end_time=now + timedelta(hours=1))
    db.add_all([future_test, live_test])
    db.flush()
    db.add(CodingTestProblem(coding_test_id=future_test.id, problem_id=future_p.id, marks=10.0))
    db.add(CodingTestProblem(coding_test_id=live_test.id, problem_id=live_p.id, marks=10.0))

    a_alice = Assignment(title="Alice HW", description="d", created_by=w["teacher"].id)
    a_bob = Assignment(title="Bob HW", description="d", created_by=w["teacher"].id)
    db.add_all([a_alice, a_bob])
    db.flush()
    db.add(AssignmentProblem(assignment_id=a_alice.id, problem_id=assigned_p.id, marks=10.0))
    db.add(AssignmentStudent(assignment_id=a_alice.id, student_id=w["alice"].id, status="assigned"))
    db.add(AssignmentStudent(assignment_id=a_bob.id, student_id=w["bob"].id, status="assigned"))
    db.commit()

    w.update(
        practice_id=practice.id, future_pid=future_p.id, live_pid=live_p.id, assigned_pid=assigned_p.id,
        future_test_id=future_test.id, live_test_id=live_test.id,
        alice_assignment_id=a_alice.id, bob_assignment_id=a_bob.id,
    )
    # Detach to plain values (ORM instances expire once the session closes).
    ids = {k: v.id for k, v in w.items() if isinstance(v, User)}
    emails = {k: v.email for k, v in w.items() if isinstance(v, User)}
    w = {k: v for k, v in w.items() if not isinstance(v, User)}
    w["ids"] = ids
    w["emails"] = emails
    db.close()
    yield w


def auth(user_id: int) -> dict:
    """Bearer header for a user id (token is signed with the test SECRET_KEY)."""
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == user_id).first()
        return {"Authorization": f"Bearer {create_access_token(user)}"}
    finally:
        db.close()
