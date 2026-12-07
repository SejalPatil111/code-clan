"""Phase 6: AI Mentor privacy, conversation CRUD, Gemini Flash integration (mocked), and limits."""
from app.routers import ai_mentor as mentor_router
from app.services import gemini_mentor

from .conftest import auth


def test_mentor_requires_authentication(client, world):
    assert client.get("/ai-mentor/status").status_code == 401
    assert client.get("/ai-mentor/conversations").status_code == 401
    assert client.post("/ai-mentor/conversations", json={}).status_code == 401


def test_mentor_status_never_exposes_api_key(client, world, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-SECRET-DO-NOT-LEAK")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    r = client.get("/ai-mentor/status", headers=auth(world["ids"]["alice"]))
    assert r.status_code == 200, r.text
    assert r.json()["configured"] is True
    assert r.json()["model"] == "gemini-2.5-flash"
    assert "AIza-SECRET-DO-NOT-LEAK" not in r.text


def test_conversation_lifecycle_and_strict_privacy(client, world, monkeypatch):
    captured = []

    def _fake_reply(history, level="beginner", language=None):
        captured.append((list(history), level, language))
        return f"Hint ({level}): check your loop boundary."

    monkeypatch.setattr(mentor_router, "generate_mentor_reply", _fake_reply)

    alice = auth(world["ids"]["alice"])
    bob = auth(world["ids"]["bob"])
    teacher = auth(world["ids"]["teacher"])
    admin = auth(world["ids"]["admin"])

    c = client.post("/ai-mentor/conversations", json={}, headers=alice)
    assert c.status_code == 201
    cid = c.json()["id"]

    # First turn
    m1 = client.post(
        f"/ai-mentor/conversations/{cid}/messages",
        json={"message": "Why does my binary search loop forever?", "level": "beginner", "language": "python", "code": "while l <= r: mid = (l+r)//2"},
        headers=alice,
    )
    assert m1.status_code == 200, m1.text
    body = m1.json()
    assert "Hint (beginner)" in body["assistant_message"]["content"]
    assert body["title"].startswith("Why does my binary search")
    assert body["daily_used"] == 1

    # Second turn passes prior conversation context
    m2 = client.post(
        f"/ai-mentor/conversations/{cid}/messages",
        json={"message": "What if l == r?", "level": "intermediate"},
        headers=alice,
    )
    assert m2.status_code == 200
    assert len(captured[-1][0]) == 3  # user1, model1, user2
    assert captured[-1][1] == "intermediate"

    # Privacy: another student, a teacher, and an admin MUST NOT access Alice's conversation
    for other in (bob, teacher, admin):
        assert client.get(f"/ai-mentor/conversations/{cid}", headers=other).status_code == 404
        assert client.post(f"/ai-mentor/conversations/{cid}/messages", json={"message": "hi"}, headers=other).status_code == 404
        assert client.post(f"/ai-mentor/conversations/{cid}/clear", headers=other).status_code == 404
        assert client.delete(f"/ai-mentor/conversations/{cid}", headers=other).status_code == 404
        assert cid not in [x["id"] for x in client.get("/ai-mentor/conversations", headers=other).json()]

    # Clear conversation
    clr = client.post(f"/ai-mentor/conversations/{cid}/clear", headers=alice)
    assert clr.status_code == 200 and clr.json()["messages"] == []

    # Delete conversation
    assert client.delete(f"/ai-mentor/conversations/{cid}", headers=alice).status_code == 200
    assert client.get(f"/ai-mentor/conversations/{cid}", headers=alice).status_code == 404


def test_mentor_quota_missing_key_and_rate_limits(client, world, monkeypatch):
    alice = auth(world["ids"]["alice"])
    cid = client.post("/ai-mentor/conversations", json={}, headers=alice).json()["id"]

    # Missing key -> friendly 503
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    r = client.post(f"/ai-mentor/conversations/{cid}/messages", json={"message": "Explain recursion"}, headers=alice)
    assert r.status_code == 503

    # Quota 429 from Gemini -> friendly 429
    def _quota(*args, **kwargs):
        raise gemini_mentor.MentorQuotaError("Free-tier daily quota reached.")

    monkeypatch.setattr(mentor_router, "generate_mentor_reply", _quota)
    r2 = client.post(f"/ai-mentor/conversations/{cid}/messages", json={"message": "Explain recursion"}, headers=alice)
    assert r2.status_code == 429

    # Prompt length cap
    monkeypatch.setenv("GEMINI_MAX_PROMPT_CHARS", "600")
    r3 = client.post(f"/ai-mentor/conversations/{cid}/messages", json={"message": "a" * 700}, headers=alice)
    assert r3.status_code == 400

    # Per-student per-minute rate limit does not block another student
    monkeypatch.setattr(mentor_router, "generate_mentor_reply", lambda *a, **k: "ok")
    monkeypatch.setattr(mentor_router.mentor_user_window, "limit", 2)
    mentor_router.mentor_user_window.clear()
    assert client.post(f"/ai-mentor/conversations/{cid}/messages", json={"message": "1"}, headers=alice).status_code == 200
    assert client.post(f"/ai-mentor/conversations/{cid}/messages", json={"message": "2"}, headers=alice).status_code == 200
    assert client.post(f"/ai-mentor/conversations/{cid}/messages", json={"message": "3"}, headers=alice).status_code == 429

    # Bob is unaffected by Alice's rate limit
    bob = auth(world["ids"]["bob"])
    bob_cid = client.post("/ai-mentor/conversations", json={}, headers=bob).json()["id"]
    assert client.post(f"/ai-mentor/conversations/{bob_cid}/messages", json={"message": "hi"}, headers=bob).status_code == 200
