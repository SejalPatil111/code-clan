"""Phase 2: Teacher/Admin Edit & Soft-Delete CRUD for Problems, Assignments, Coding Tests, Practicals."""
from datetime import datetime, timedelta

from app.database import SessionLocal
from app.models import (
    AcademicPractical,
    AcademicPracticalStudent,
    Assignment,
    CodingTest,
    CodingTestStudent,
    Problem,
    Submission,
)

from .conftest import auth


def test_students_cannot_edit_or_delete_any_activity(client, world):
    alice = auth(world["ids"]["alice"])
    assert client.put(f"/problems/{world['practice_id']}", json={"title": "Hacked"}, headers=alice).status_code == 403
    assert client.delete(f"/problems/{world['practice_id']}", headers=alice).status_code == 403
    assert client.patch(f"/assignments/{world['alice_assignment_id']}", json={"title": "Hacked"}, headers=alice).status_code == 403
    assert client.delete(f"/assignments/{world['alice_assignment_id']}", headers=alice).status_code == 403
    assert client.patch(f"/coding-tests/{world['live_test_id']}", json={"title": "Hacked"}, headers=alice).status_code == 403
    assert client.delete(f"/coding-tests/{world['live_test_id']}", headers=alice).status_code == 403


def test_problem_edit_and_soft_delete_preserves_submissions(client, world):
    teacher = auth(world["ids"]["teacher"])
    pid = world["practice_id"]

    # Seed an existing student submission for this problem
    db = SessionLocal()
    sub = Submission(user_id=world["ids"]["alice"], problem_id=pid, code="print(3)", language="python", status="Accepted", score=10.0)
    db.add(sub); db.commit(); sid = sub.id; db.close()

    # Edit via PATCH
    r = client.patch(f"/problems/{pid}", json={"title": "Updated Practice Sum", "difficulty": "Medium", "topic": "Arithmetic"}, headers=teacher)
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "Updated Practice Sum"
    assert r.json()["difficulty"] == "Medium"
    assert r.json()["topic"] == "Arithmetic"

    # Invalid evaluation_type rejected
    assert client.patch(f"/problems/{pid}", json={"evaluation_type": "bogus"}, headers=teacher).status_code == 400

    # Soft delete
    d = client.delete(f"/problems/{pid}", headers=teacher)
    assert d.status_code == 200 and d.json()["archived"] is True

    # Disappears from active problem list for both teacher and student
    ids_after = [p["id"] for p in client.get("/problems", headers=teacher).json()]
    assert pid not in ids_after
    assert client.get(f"/problems/{pid}", headers=auth(world["ids"]["alice"])).status_code == 404

    # Historical submission is completely intact
    db = SessionLocal()
    assert db.get(Submission, sid) is not None
    assert db.get(Problem, pid).archived_at is not None
    db.close()

    # Deleting again returns 404
    assert client.delete(f"/problems/{pid}", headers=teacher).status_code == 404


def test_assignment_edit_and_soft_delete_preserves_submissions(client, world):
    teacher = auth(world["ids"]["teacher"])
    aid = world["alice_assignment_id"]

    db = SessionLocal()
    sub = Submission(
        user_id=world["ids"]["alice"], problem_id=world["assigned_pid"],
        assignment_id=aid, submission_type="assignment", code="print(1)", language="python", status="Accepted", score=10.0,
    )
    db.add(sub); db.commit(); sid = sub.id; db.close()

    new_deadline = (datetime.utcnow() + timedelta(days=7)).isoformat()
    r = client.put(
        f"/assignments/{aid}",
        json={
            "title": "Alice HW Extended",
            "description": "Updated instructions",
            "deadline": new_deadline,
            "problem_ids": [world["assigned_pid"], world["practice_id"]],
            "student_ids": [world["ids"]["bob"]],  # alice already submitted -> her record must stay protected
        },
        headers=teacher,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["title"] == "Alice HW Extended"
    assert len(data["problems"]) == 2
    assert {s["student_id"] for s in data["students"]} == {world["ids"]["alice"], world["ids"]["bob"]}

    # Invalid date range rejected
    bad = client.patch(
        f"/assignments/{aid}",
        json={"start_date": "2027-05-10T10:00:00", "deadline": "2027-05-01T10:00:00"},
        headers=teacher,
    )
    assert bad.status_code == 400

    # Soft delete
    assert client.delete(f"/assignments/{aid}", headers=teacher).status_code == 200
    assert aid not in [a["id"] for a in client.get("/assignments", headers=teacher).json()]
    db = SessionLocal()
    assert db.get(Submission, sid) is not None
    assert db.get(Assignment, aid).archived_at is not None
    db.close()


def test_coding_test_edit_safeguards_and_soft_delete(client, world):
    teacher = auth(world["ids"]["teacher"])
    tid = world["live_test_id"]

    # Record a student attempt and submission
    db = SessionLocal()
    db.add(CodingTestStudent(coding_test_id=tid, student_id=world["ids"]["alice"], status="completed", score=10.0, xp_awarded=True, xp_awarded_amount=10))
    sub = Submission(
        user_id=world["ids"]["alice"], problem_id=world["live_pid"],
        coding_test_id=tid, submission_type="coding_test", code="print(3)", language="python", status="Accepted", score=10.0,
    )
    db.add(sub); db.commit(); sid = sub.id; db.close()

    # Safeguard 1: cannot shorten duration once attempts exist
    assert client.patch(f"/coding-tests/{tid}", json={"duration": 30}, headers=teacher).status_code == 409

    # Safeguard 2: cannot remove a problem that has student submissions
    assert client.patch(f"/coding-tests/{tid}", json={"problem_ids": [world["practice_id"]]}, headers=teacher).status_code == 409

    # Extending duration & adding a problem & editing title is allowed
    ok = client.patch(
        f"/coding-tests/{tid}",
        json={"title": "Live Test Extended", "duration": 90, "problem_ids": [world["live_pid"], world["practice_id"]]},
        headers=teacher,
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["title"] == "Live Test Extended"
    assert ok.json()["duration"] == 90

    # Soft delete preserves attempts, XP, and submissions
    assert client.delete(f"/coding-tests/{tid}", headers=teacher).status_code == 200
    assert tid not in [t["id"] for t in client.get("/coding-tests", headers=teacher).json()]
    db = SessionLocal()
    assert db.get(Submission, sid) is not None
    cts = db.query(CodingTestStudent).filter(CodingTestStudent.coding_test_id == tid).one()
    assert cts.status == "completed" and cts.xp_awarded is True
    assert db.get(CodingTest, tid).archived_at is not None
    db.close()


def test_practical_edit_and_soft_delete_preserves_records(client, world):
    teacher = auth(world["ids"]["teacher"])
    db = SessionLocal()
    p = AcademicPractical(
        practical_number=1, title="Lab 1", subject_name="DSA", max_marks=10.0, created_by=world["ids"]["teacher"]
    )
    db.add(p); db.flush()
    ps = AcademicPracticalStudent(
        practical_id=p.id, student_id=world["ids"]["alice"], status="Evaluated",
        submitted_at=datetime.utcnow(), marks_obtained=9.5, teacher_feedback="Great",
    )
    db.add(ps); db.commit(); pid = p.id; ps_id = ps.id; db.close()

    r = client.put(
        f"/practicals/{pid}",
        json={"title": "Lab 1 - Stacks", "objectives": "Implement stack", "max_marks": 20.0, "student_ids": [world["ids"]["bob"]]},
        headers=teacher,
    )
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "Lab 1 - Stacks"
    # Alice's evaluated record is preserved even though only bob was passed in student_ids
    assert {s["student_id"] for s in r.json()["students"]} == {world["ids"]["alice"], world["ids"]["bob"]}

    assert client.delete(f"/practicals/{pid}", headers=teacher).status_code == 200
    assert pid not in [x["id"] for x in client.get("/practicals", headers=teacher).json()]
    db = SessionLocal()
    rec = db.get(AcademicPracticalStudent, ps_id)
    assert rec is not None and rec.marks_obtained == 9.5
    assert db.get(AcademicPractical, pid).archived_at is not None
    db.close()
