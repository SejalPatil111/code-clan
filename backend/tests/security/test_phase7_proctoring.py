"""Phase 7: Server-side Coding Test Proctoring audit trail tests."""
from .conftest import auth


def test_proctoring_event_logging_and_teacher_summary(client, world):
    alice = auth(world["ids"]["alice"])
    teacher = auth(world["ids"]["teacher"])
    tid = world["live_test_id"]

    # Unauthenticated rejected
    assert client.post(f"/coding-tests/{tid}/proctoring/events", json={"event_type": "tab_switch"}).status_code == 401

    # Future test rejected
    assert client.post(
        f"/coding-tests/{world['future_test_id']}/proctoring/events",
        json={"event_type": "tab_switch"},
        headers=alice,
    ).status_code == 400

    # Valid events logged against authenticated student (any spoofed student_id in body is ignored)
    r1 = client.post(
        f"/coding-tests/{tid}/proctoring/events",
        json={"event_type": "tab_switch", "detail": "visibility hidden", "student_id": world["ids"]["bob"]},
        headers=alice,
    )
    assert r1.status_code == 201, r1.text
    assert r1.json()["student_id"] == world["ids"]["alice"]

    r2 = client.post(
        f"/coding-tests/{tid}/proctoring/events",
        json={"event_type": "paste_attempt"},
        headers=alice,
    )
    assert r2.status_code == 201

    # Invalid event type rejected
    assert client.post(
        f"/coding-tests/{tid}/proctoring/events",
        json={"event_type": "webcam_hack"},
        headers=alice,
    ).status_code == 422

    # Students cannot read summaries
    assert client.get(f"/coding-tests/{tid}/proctoring/summary", headers=alice).status_code == 403
    assert client.get("/teacher/proctoring/overview", headers=alice).status_code == 403

    # Teachers see grouped summary + honest disclaimer
    summary = client.get(f"/coding-tests/{tid}/proctoring/summary", headers=teacher)
    assert summary.status_code == 200, summary.text
    data = summary.json()
    assert data["total_events"] == 2
    assert "audit trail" in data["disclaimer"].lower()
    assert len(data["students"]) == 1
    assert data["students"][0]["student_id"] == world["ids"]["alice"]
    assert data["students"][0]["counts_by_type"] == {"tab_switch": 1, "paste_attempt": 1}

    overview = client.get("/teacher/proctoring/overview", headers=teacher)
    assert overview.status_code == 200 and len(overview.json()) == 1
    assert overview.json()[0]["flagged_students"] == 1
