"""Phase 1: large submissions must round-trip (MEDIUMTEXT on MySQL; SQLite has no limit)."""

import json

import pytest

from app.database import SessionLocal
from app.models import Submission

from .conftest import auth


@pytest.fixture()
def no_grading(monkeypatch):
    import main

    monkeypatch.setattr(main, "GRADER_URL", "http://grader.invalid")  # queue only; no inline grading thread


def _post(client, uid, pid, **body):
    payload = {"problem_id": pid, "language": "python"}
    payload.update(body)
    return client.post("/submissions", json=payload, headers=auth(uid))


def test_single_file_over_64kb_is_stored_intact(client, world, no_grading):
    code = "# " + ("x" * 100) + "\n"
    code = code * 1000 + "print(3)\n"  # ~100 KB, well over MySQL TEXT (64 KB), under the 256 KB API cap
    assert 65_535 < len(code.encode()) < 262_144
    r = _post(client, world["ids"]["alice"], world["practice_id"], code=code)
    assert r.status_code == 201, r.text
    db = SessionLocal()
    try:
        row = db.query(Submission).filter(Submission.id == r.json()["id"]).one()
        assert row.code == code
    finally:
        db.close()


def test_single_file_at_api_limit_is_stored(client, world, no_grading):
    code = "a" * 262_144
    r = _post(client, world["ids"]["alice"], world["practice_id"], code=code)
    assert r.status_code == 201, r.text


def test_single_file_above_api_limit_rejected(client, world, no_grading):
    r = _post(client, world["ids"]["alice"], world["practice_id"], code="a" * 262_145)
    assert r.status_code == 422


def test_multifile_between_64kb_and_512kb_is_stored(client, world, no_grading):
    files = {f"src/m{i}.py": ("y = 1\n" * 12_000) for i in range(6)}  # 6 x ~72 KB = ~432 KB
    total = sum(len(v.encode()) for v in files.values())
    assert 65_535 < total <= 512 * 1024
    r = _post(client, world["ids"]["alice"], world["practice_id"], code="print(1)", files=files, entry_point="src/m0.py")
    assert r.status_code == 201, r.text
    db = SessionLocal()
    try:
        row = db.query(Submission).filter(Submission.id == r.json()["id"]).one()
        assert len(row.files_json) > 65_535
        assert json.loads(row.files_json) == files
    finally:
        db.close()


def test_multifile_over_512kb_rejected(client, world, no_grading):
    files = {f"f{i}.py": ("z" * 100_000) for i in range(6)}  # 600 KB
    r = _post(client, world["ids"]["alice"], world["practice_id"], code="print(1)", files=files)
    assert r.status_code == 400
