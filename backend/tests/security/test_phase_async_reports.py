"""Phase 2: Automated security & workflow tests for async report generation jobs."""
from __future__ import annotations

import io
import time
from pathlib import Path
from openpyxl import load_workbook

from app.auth import create_access_token
from app.database import SessionLocal
from app.models import User
from app.services import report_jobs


def _auth(user_id: int) -> dict:
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.id == user_id).first()
        return {"Authorization": f"Bearer {create_access_token(u)}"}
    finally:
        db.close()


def _wait_completed(client, headers, job_id, timeout=15.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        r = client.get(f"/teacher/reports/jobs/{job_id}", headers=headers)
        assert r.status_code == 200
        last = r.json()
        if last["status"] not in ("queued", "processing"):
            return last
        time.sleep(0.1)
    return last


def test_async_report_job_lifecycle_owner_isolation_rbac_and_expiry(client, world):
    teacher_a = world["ids"]["teacher"]
    alice_id = world["ids"]["alice"]
    db = SessionLocal()
    try:
        tb = User(name="Teacher B", email="teacher_b_async@test.local", role="teacher", password_hash="x", is_active=True)
        db.add(tb)
        db.commit()
        db.refresh(tb)
        teacher_b = tb.id
    finally:
        db.close()
    h_a = _auth(teacher_a)
    h_b = _auth(teacher_b)
    h_alice = _auth(alice_id)

    # Create a course owned by teacher A and enroll Alice
    c_id = client.post(
        "/courses",
        headers=h_a,
        json={"name": "Async Report Course", "academic_year": "Third Year", "department": "AI & DS", "division": "A"},
    ).json()["id"]
    client.post(f"/courses/{c_id}/students", headers=h_a, json={"student_ids": [alice_id]})

    # 1. Student cannot enqueue or list report jobs (403)
    assert client.post(
        "/teacher/reports/jobs",
        headers=h_alice,
        json={"category": "class_report", "format": "xlsx", "course_id": c_id},
    ).status_code == 403
    assert client.get("/teacher/reports/jobs", headers=h_alice).status_code == 403

    # 2. Unauthorized teacher B cannot enqueue a report for teacher A's course (403)
    assert client.post(
        "/teacher/reports/jobs",
        headers=h_b,
        json={"category": "class_report", "format": "xlsx", "course_id": c_id},
    ).status_code == 403

    # 3. Teacher A enqueues async Excel class report -> 202 Accepted
    r_create = client.post(
        "/teacher/reports/jobs",
        headers=h_a,
        json={"category": "class_report", "format": "xlsx", "course_id": c_id},
    )
    assert r_create.status_code == 202
    job = r_create.json()
    job_id = job["job_id"]
    assert len(job_id) >= 24  # Unpredictable cryptographic token

    # Wait for background worker to finish
    done = _wait_completed(client, h_a, job_id)
    assert done["status"] == "completed", done
    assert done["download_ready"] is True
    assert done["progress"] == 100

    # 4. Owner isolation: Teacher B gets 404 on poll, download, and delete
    assert client.get(f"/teacher/reports/jobs/{job_id}", headers=h_b).status_code == 404
    assert client.get(f"/teacher/reports/jobs/{job_id}/download", headers=h_b).status_code == 404
    assert client.delete(f"/teacher/reports/jobs/{job_id}", headers=h_b).status_code == 404
    assert client.get(f"/teacher/reports/jobs/{job_id}/download", headers=h_alice).status_code == 403

    # 5. Teacher A downloads valid 8-sheet Excel workbook with security headers
    r_dl = client.get(f"/teacher/reports/jobs/{job_id}/download", headers=h_a)
    assert r_dl.status_code == 200
    assert r_dl.headers.get("x-content-type-options") == "nosniff"
    assert "no-store" in (r_dl.headers.get("cache-control") or "")
    wb = load_workbook(io.BytesIO(r_dl.content))
    assert "Student-Wise Performance" in wb.sheetnames
    assert len(wb.sheetnames) == 8

    # 6. Teacher A lists jobs and sees this job
    r_list = client.get("/teacher/reports/jobs", headers=h_a)
    assert r_list.status_code == 200
    assert any(j["job_id"] == job_id for j in r_list.json()["jobs"])

    # 7. Expiry enforcement: force expires_at_ts into the past -> status becomes expired, file deleted, download returns 410
    raw = report_jobs.get_job_raw(job_id)
    saved_path = Path(raw["file_path"])
    assert saved_path.exists()
    raw["expires_at_ts"] = int(time.time()) - 10
    report_jobs._save_job(raw)

    r_exp = client.get(f"/teacher/reports/jobs/{job_id}", headers=h_a)
    assert r_exp.status_code == 200
    assert r_exp.json()["status"] == "expired"
    assert not saved_path.exists()
    assert client.get(f"/teacher/reports/jobs/{job_id}/download", headers=h_a).status_code == 410
