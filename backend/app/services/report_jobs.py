"""
Phase 2: Redis-backed asynchronous academic report generation service.

Architecture:
- When REDIS_URL is configured (Docker dev/prod), jobs are stored in Redis Hashes
  and dispatched via a Redis list (`codeclan:report_queue`) consumed by one or more
  independent `report-worker` containers (`python -m app.services.report_worker`).
- When REDIS_URL is unset (single-process local dev / pytest without Redis), jobs
  use an identical state machine backed by an in-memory store and a background
  daemon worker thread. No functionality is mocked or skipped.

Security guarantees:
- Cryptographically random 24-byte URL-safe job IDs (`secrets.token_urlsafe(24)`).
- Strict owner binding (`owner_id`, `course_id`, `student_id`) checked on enqueue,
  status polling, cancellation, and download.
- Generated files are written to a private directory (`REPORT_STORAGE_DIR`), never
  under any static web root, and are automatically deleted after `REPORT_JOB_TTL_SECONDS`.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("codeclan.report_jobs")

QUEUE_KEY = os.getenv("REPORT_QUEUE_KEY", "codeclan:report_queue")
JOB_KEY_PREFIX = os.getenv("REPORT_JOB_KEY_PREFIX", "codeclan:report_job:")
OWNER_INDEX_PREFIX = os.getenv("REPORT_OWNER_INDEX_PREFIX", "codeclan:report_owner:")
DEDUP_PREFIX = os.getenv("REPORT_DEDUP_PREFIX", "codeclan:report_dedup:")
JOB_TTL_SECONDS = int(os.getenv("REPORT_JOB_TTL_SECONDS", "1800"))  # 30 minutes
MAX_OWNER_JOBS = 25

VALID_STATUSES = ("queued", "processing", "completed", "failed", "expired", "cancelled")

_redis_client = None
_redis_checked = False

# Thread-safe in-process fallback store (used only when REDIS_URL is unset)
_mem_lock = threading.Lock()
_mem_jobs: Dict[str, Dict[str, Any]] = {}
_mem_owner_index: Dict[int, List[str]] = {}
_mem_dedup: Dict[str, str] = {}


def get_storage_dir() -> Path:
    raw = os.getenv("REPORT_STORAGE_DIR", "").strip()
    base = Path(raw) if raw else Path(tempfile.gettempdir()) / "codeclan_reports"
    base.mkdir(parents=True, exist_ok=True)
    return base.resolve()


def _get_redis():
    global _redis_client, _redis_checked
    url = os.getenv("REDIS_URL", "").strip()
    if not url:
        return None
    if _redis_checked and _redis_client is not None:
        return _redis_client
    try:
        import redis

        client = redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=float(os.getenv("REDIS_TIMEOUT_SECONDS", "2.0")),
            socket_timeout=float(os.getenv("REDIS_TIMEOUT_SECONDS", "5.0")),
        )
        client.ping()
        _redis_client = client
        _redis_checked = True
        return _redis_client
    except Exception as exc:
        logger.warning("Redis unavailable for report jobs (%s); using in-process fallback.", exc)
        _redis_client = None
        _redis_checked = False
        return None


def reset_redis_cache() -> None:
    """Test helper to force re-reading REDIS_URL."""
    global _redis_client, _redis_checked
    _redis_client = None
    _redis_checked = False


def _now_ts() -> int:
    return int(time.time())


def _iso_from_ts(ts: Optional[int]) -> Optional[str]:
    if not ts:
        return None
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).isoformat()


def _dedup_fingerprint(owner_id: int, params: Dict[str, Any]) -> str:
    canonical = json.dumps({"owner_id": owner_id, **params}, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def _safe_delete_file(file_path: Optional[str]) -> None:
    if not file_path:
        return
    try:
        p = Path(file_path).resolve()
        if p.parent == get_storage_dir() and p.exists():
            p.unlink(missing_ok=True)
    except OSError:
        pass


def _save_job(job: Dict[str, Any]) -> None:
    r = _get_redis()
    jid = job["job_id"]
    if r is not None:
        key = f"{JOB_KEY_PREFIX}{jid}"
        payload = {k: json.dumps(v) if isinstance(v, (dict, list, bool)) or v is None else str(v) for k, v in job.items()}
        r.hset(key, mapping=payload)
        # Keep metadata slightly longer than file TTL so clients see "expired" cleanly
        r.expire(key, JOB_TTL_SECONDS + 3600)
        return
    with _mem_lock:
        _mem_jobs[jid] = dict(job)


def _deserialize_redis_job(raw: Dict[str, str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in raw.items():
        if k in ("params",):
            out[k] = json.loads(v)
        elif k in ("owner_id", "course_id", "student_id", "progress", "created_at_ts", "updated_at_ts", "expires_at_ts", "file_size"):
            if v in ("null", "None", ""):
                out[k] = None
            else:
                out[k] = int(v)
        elif k in ("deduplicated",):
            out[k] = v.lower() == "true"
        else:
            out[k] = None if v == "null" else v
    return out


def get_job_raw(job_id: str) -> Optional[Dict[str, Any]]:
    r = _get_redis()
    job: Optional[Dict[str, Any]] = None
    if r is not None:
        raw = r.hgetall(f"{JOB_KEY_PREFIX}{job_id}")
        if raw:
            job = _deserialize_redis_job(raw)
    else:
        with _mem_lock:
            stored = _mem_jobs.get(job_id)
            if stored:
                job = dict(stored)

    if not job:
        return None

    # Enforce expiration lazily as well as in the background reaper
    exp = job.get("expires_at_ts")
    if exp and _now_ts() > int(exp) and job.get("status") == "completed":
        _safe_delete_file(job.get("file_path"))
        job["status"] = "expired"
        job["file_path"] = None
        job["updated_at_ts"] = _now_ts()
        _save_job(job)
    return job


def serialize_job_public(job: Dict[str, Any]) -> Dict[str, Any]:
    """Return safe public job metadata (never exposes server filesystem paths)."""
    status_val = job.get("status", "queued")
    return {
        "job_id": job["job_id"],
        "status": status_val,
        "progress": int(job.get("progress") or 0),
        "category": job.get("params", {}).get("category"),
        "format": job.get("params", {}).get("format"),
        "course_id": job.get("course_id"),
        "student_id": job.get("student_id"),
        "filename": job.get("filename"),
        "file_size": job.get("file_size"),
        "error": job.get("error"),
        "deduplicated": bool(job.get("deduplicated", False)),
        "download_ready": status_val == "completed" and bool(job.get("file_path")),
        "download_url": f"/teacher/reports/jobs/{job['job_id']}/download" if status_val == "completed" else None,
        "created_at": _iso_from_ts(job.get("created_at_ts")),
        "updated_at": _iso_from_ts(job.get("updated_at_ts")),
        "expires_at": _iso_from_ts(job.get("expires_at_ts")),
        "backend": "redis" if _get_redis() is not None else "local_thread",
    }


def enqueue_report_job(
    owner_id: int,
    owner_role: str,
    params: Dict[str, Any],
) -> Dict[str, Any]:
    """Create and enqueue a report generation job (deduplicating identical in-flight jobs)."""
    fp = _dedup_fingerprint(owner_id, params)
    r = _get_redis()

    # Deduplication check: reuse an identical queued/processing job by the same teacher
    existing_jid: Optional[str] = None
    if r is not None:
        existing_jid = r.get(f"{DEDUP_PREFIX}{fp}")
    else:
        with _mem_lock:
            existing_jid = _mem_dedup.get(fp)

    if existing_jid:
        existing = get_job_raw(existing_jid)
        if existing and existing.get("owner_id") == owner_id and existing.get("status") in ("queued", "processing"):
            existing["deduplicated"] = True
            return existing

    job_id = secrets.token_urlsafe(24)
    now = _now_ts()
    job: Dict[str, Any] = {
        "job_id": job_id,
        "owner_id": int(owner_id),
        "owner_role": str(owner_role),
        "course_id": params.get("course_id"),
        "student_id": params.get("student_id"),
        "params": params,
        "status": "queued",
        "progress": 5,
        "filename": None,
        "media_type": None,
        "file_path": None,
        "file_size": None,
        "error": None,
        "dedup_fp": fp,
        "deduplicated": False,
        "created_at_ts": now,
        "updated_at_ts": now,
        "expires_at_ts": now + JOB_TTL_SECONDS,
    }
    _save_job(job)

    if r is not None:
        r.setex(f"{DEDUP_PREFIX}{fp}", 300, job_id)
        owner_key = f"{OWNER_INDEX_PREFIX}{owner_id}"
        r.lpush(owner_key, job_id)
        r.ltrim(owner_key, 0, MAX_OWNER_JOBS - 1)
        r.expire(owner_key, JOB_TTL_SECONDS + 3600)
        r.rpush(QUEUE_KEY, job_id)
    else:
        with _mem_lock:
            _mem_dedup[fp] = job_id
            lst = _mem_owner_index.setdefault(owner_id, [])
            lst.insert(0, job_id)
            del lst[MAX_OWNER_JOBS:]
        # Spawn a daemon worker thread in local/no-Redis mode
        t = threading.Thread(target=process_report_job, args=(job_id,), daemon=True)
        t.start()

    return job


def list_owner_jobs(owner_id: int) -> List[Dict[str, Any]]:
    r = _get_redis()
    jids: List[str] = []
    if r is not None:
        jids = r.lrange(f"{OWNER_INDEX_PREFIX}{owner_id}", 0, MAX_OWNER_JOBS - 1)
    else:
        with _mem_lock:
            jids = list(_mem_owner_index.get(owner_id, []))
    out = []
    for jid in jids:
        job = get_job_raw(jid)
        if job and job.get("owner_id") == owner_id:
            out.append(serialize_job_public(job))
    return out


def cancel_or_delete_job(job_id: str, owner_id: int) -> Optional[Dict[str, Any]]:
    job = get_job_raw(job_id)
    if not job or int(job.get("owner_id", -1)) != int(owner_id):
        return None
    _safe_delete_file(job.get("file_path"))
    job["file_path"] = None
    if job["status"] in ("queued", "processing"):
        job["status"] = "cancelled"
        job["error"] = "Cancelled by user."
    else:
        job["status"] = "expired"
    job["updated_at_ts"] = _now_ts()
    _save_job(job)
    _clear_dedup(job)
    return job


def _clear_dedup(job: Dict[str, Any]) -> None:
    fp = job.get("dedup_fp")
    if not fp:
        return
    r = _get_redis()
    if r is not None:
        r.delete(f"{DEDUP_PREFIX}{fp}")
    else:
        with _mem_lock:
            if _mem_dedup.get(fp) == job.get("job_id"):
                _mem_dedup.pop(fp, None)


def process_report_job(job_id: str) -> None:
    """
    Execute a single queued report job inside a fresh SQLAlchemy session.
    Called by `report_worker.py` (Redis mode) or background thread (local mode).
    """
    job = get_job_raw(job_id)
    if not job:
        return
    if job.get("status") == "cancelled":
        _clear_dedup(job)
        return

    job["status"] = "processing"
    job["progress"] = 20
    job["updated_at_ts"] = _now_ts()
    _save_job(job)

    from app.database import SessionLocal
    from app.models import User
    from app.services.courses import get_teacher_scoped_student_ids
    from app.services.report_data import (
        build_detailed_class_report_data,
        build_detailed_student_report_data,
    )
    from app.services.report_export import generate_export_file

    db = SessionLocal()
    try:
        owner = db.query(User).filter(User.id == int(job["owner_id"])).first()
        if not owner or owner.role not in ("teacher", "admin"):
            raise PermissionError("Report owner is no longer an authorized teacher/admin.")

        params = job["params"]
        category = params["category"]
        fmt = params["format"]
        course_id = params.get("course_id")
        student_id = params.get("student_id")

        allowed_sids = get_teacher_scoped_student_ids(db, owner, course_id=course_id)
        job["progress"] = 45
        job["updated_at_ts"] = _now_ts()
        _save_job(job)

        if category in ("student_records", "student_report"):
            if student_id is None:
                raise ValueError("student_id is required for individual student exports.")
            if allowed_sids is not None and int(student_id) not in set(allowed_sids):
                raise PermissionError("Not authorized to export records for this student.")
            student = db.query(User).filter(User.id == int(student_id), User.role == "student").first()
            if not student:
                raise ValueError("Student not found.")
            data = build_detailed_student_report_data(
                db,
                student=student,
                generated_by=owner,
                course_id=course_id,
                period=params.get("period", "monthly"),
                start_date=params.get("start_date"),
                end_date=params.get("end_date"),
                activity_type=params.get("activity_type"),
                submission_status=params.get("submission_status"),
            )
        else:
            if student_id is not None and allowed_sids is not None and int(student_id) not in set(allowed_sids):
                raise PermissionError("Not authorized to export records for this student.")
            data = build_detailed_class_report_data(
                db,
                generated_by=owner,
                course_id=course_id,
                student_id=student_id,
                period=params.get("period", "monthly"),
                start_date=params.get("start_date"),
                end_date=params.get("end_date"),
                assignment_id=params.get("assignment_id"),
                practical_id=params.get("practical_id"),
                coding_test_id=params.get("coding_test_id"),
                academic_year=params.get("academic_year"),
                division=params.get("division"),
                semester=params.get("semester"),
                roll_number=params.get("roll_number"),
                activity_type=params.get("activity_type"),
                submission_status=params.get("submission_status"),
                allowed_student_ids=allowed_sids,
            )

        # Check cancellation before heavy file rendering
        refreshed = get_job_raw(job_id)
        if refreshed and refreshed.get("status") == "cancelled":
            _clear_dedup(job)
            return

        job["progress"] = 75
        job["updated_at_ts"] = _now_ts()
        _save_job(job)

        file_bytes, media_type, filename = generate_export_file(
            category=category,
            fmt=fmt,
            analytics_data=data,
            include_charts=bool(params.get("include_charts", True)),
        )

        # Re-check cancellation before persisting output
        refreshed = get_job_raw(job_id)
        if refreshed and refreshed.get("status") == "cancelled":
            _clear_dedup(job)
            return

        storage = get_storage_dir()
        ext = Path(filename).suffix or f".{fmt}"
        out_path = storage / f"{job_id}{ext}"
        out_path.write_bytes(file_bytes)
        try:
            os.chmod(out_path, 0o600)
        except OSError:
            pass

        now = _now_ts()
        job["status"] = "completed"
        job["progress"] = 100
        job["filename"] = filename
        job["media_type"] = media_type
        job["file_path"] = str(out_path)
        job["file_size"] = len(file_bytes)
        job["error"] = None
        job["updated_at_ts"] = now
        job["expires_at_ts"] = now + JOB_TTL_SECONDS
        _save_job(job)
        _clear_dedup(job)
    except Exception as exc:
        logger.exception("Report job %s failed: %s", job_id, exc)
        job["status"] = "failed"
        job["progress"] = 100
        job["error"] = str(exc)[:400]
        job["updated_at_ts"] = _now_ts()
        _save_job(job)
        _clear_dedup(job)
    finally:
        db.close()


def cleanup_expired_files() -> int:
    """Remove any orphaned or expired files from REPORT_STORAGE_DIR."""
    removed = 0
    storage = get_storage_dir()
    cutoff = time.time() - JOB_TTL_SECONDS
    for p in storage.iterdir():
        if not p.is_file():
            continue
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
                removed += 1
        except OSError:
            pass
    return removed
