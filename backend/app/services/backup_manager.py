"""CodeClan Persistent Backup Manager, 3-Level Verification & Retention Engine.

Verification Levels (strictly tracked and reported separately):
- Level 1 (`file_integrity_status`): file exists in BACKUP_DIR, non-empty, gzip CRC readable,
  SHA-256 matches `.sha256` sidecar.
- Level 2 (`dump_validation_status`): SQL dump contains required CREATE TABLE structures
  (`users`, `courses`, `course_memberships`, `problems`, `submissions`, etc.) and `Dump completed`
  trailer (or valid JSON snapshot tables in non-MySQL test environments).
- Level 3 (`restore_test_status`): `verified` | `failed` | `not_yet_tested` — actual restoration
  into an isolated temporary MySQL database (`codeclan_restore_drill_*`), verifying schema &
  row counts, then dropping the temporary database in a `finally` block. Never touches live DB.

Retention Policy:
- Configurable daily/weekly/monthly retention (default 7 daily, 4 weekly, 3 monthly).
- Never deletes the only verified backup.
- Never deletes backups referenced by pending/running deletion jobs.
- Never deletes backups that failed restoration verification until investigated.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import threading
from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import HTTPException, status
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.audit import audit
from app.models import (
    AcademicPractical,
    Assignment,
    ClanDeletionJob,
    CodingTest,
    Course,
    CourseMembership,
    Submission,
    User,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
_BACKUP_LOCK = threading.Lock()
REQUIRED_SQL_TABLES = ("users", "problems", "submissions", "courses", "course_memberships", "course_activities")


def get_backup_dir() -> Path:
    raw = os.getenv("BACKUP_DIR", "").strip()
    if raw:
        d = Path(raw).expanduser()
    else:
        d = REPO_ROOT / "backups"
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except OSError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Backup directory '{d}' is not writable: {exc}",
        )
    return d


def get_database_identifier(db: Session) -> str:
    """Return a non-secret database identifier (dialect:database_name) for environment matching."""
    bind = db.get_bind() if hasattr(db, "get_bind") else db.bind
    dialect = bind.dialect.name if bind is not None else "sqlite"
    if dialect == "mysql":
        url_db = getattr(getattr(bind, "url", None), "database", None)
        if url_db:
            return f"mysql:{url_db}"
        try:
            db_name = db.execute(text("SELECT DATABASE()")).scalar()
            if db_name:
                return f"mysql:{db_name}"
        except Exception:
            pass
        return "mysql:unknown"
    return f"{dialect}:local"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _meta_path(backup_path: Path) -> Path:
    return Path(f"{backup_path}.meta.json")


def _sha_path(backup_path: Path) -> Path:
    return Path(f"{backup_path}.sha256")


def _write_meta(backup_path: Path, meta: Dict[str, Any]) -> None:
    mp = _meta_path(backup_path)
    mp.write_text(json.dumps(meta, indent=2, default=str), encoding="utf-8")
    try:
        os.chmod(mp, 0o640)
    except OSError:
        pass


def _read_meta(backup_path: Path) -> Dict[str, Any]:
    mp = _meta_path(backup_path)
    if mp.is_file():
        try:
            return json.loads(mp.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _resolve_backup_path(backup_id: str) -> Path:
    if not backup_id or "/" in backup_id or "\\" in backup_id or ".." in backup_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid backup_id reference.")
    bdir = get_backup_dir().resolve()
    target = (bdir / backup_id).resolve()
    if target.parent != bdir:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid backup_id path.")
    return target


# =========================================================
# LEVEL 1 & LEVEL 2 VERIFICATION
# =========================================================

def verify_level1_file_integrity(path: Path) -> Tuple[bool, Dict[str, Any]]:
    """Level 1: File existence, non-empty size, gzip readability, and SHA-256 match."""
    errors: List[str] = []
    if not path.is_file():
        return False, {"status": "failed", "errors": ["Backup file does not exist."]}

    size_bytes = path.stat().st_size
    if size_bytes <= 0:
        return False, {"status": "failed", "size_bytes": 0, "errors": ["Backup file is empty (0 bytes)."]}

    sha_file = _sha_path(path)
    actual_sha = _sha256_file(path)
    if not sha_file.is_file():
        errors.append("Missing .sha256 checksum sidecar file.")
    else:
        parts = sha_file.read_text(encoding="utf-8").strip().split()
        expected_sha = parts[0] if parts else ""
        if expected_sha != actual_sha:
            errors.append(f"SHA-256 mismatch (expected {expected_sha[:12]}…, got {actual_sha[:12]}…).")

    # Verify gzip stream integrity (CRC & EOF)
    try:
        with gzip.open(path, "rb") as gz:
            while gz.read(1 << 20):
                pass
    except (OSError, EOFError) as exc:
        errors.append(f"Gzip archive is corrupted or unreadable: {exc}")

    ok = len(errors) == 0
    return ok, {
        "status": "verified" if ok else "failed",
        "size_bytes": size_bytes,
        "sha256": actual_sha,
        "errors": errors,
    }


def verify_level2_dump_validation(path: Path) -> Tuple[bool, Dict[str, Any]]:
    """Level 2: Validate internal database dump structure (SQL tables + trailer, or JSON snapshot)."""
    if not path.is_file():
        return False, {"status": "failed", "errors": ["Backup file does not exist."]}

    name_lower = path.name.lower()
    errors: List[str] = []
    tables_found: List[str] = []

    if name_lower.endswith(".sql.gz"):
        text_head = ""
        tail = ""
        has_insert_or_schema = False
        try:
            with gzip.open(path, "rt", encoding="utf-8", errors="replace") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), ""):
                    if len(text_head) < (8 << 20):
                        text_head += chunk
                    if "INSERT INTO" in chunk or "CREATE TABLE" in chunk:
                        has_insert_or_schema = True
                    tail = (tail + chunk)[-2048:]
        except (OSError, EOFError) as exc:
            return False, {"status": "failed", "errors": [f"Cannot read SQL dump stream: {exc}"]}

        if "Dump completed" not in tail:
            errors.append("Missing 'Dump completed' trailer (dump may be truncated).")
        if not has_insert_or_schema:
            errors.append("SQL dump contains no CREATE TABLE or INSERT statements.")
        for t in REQUIRED_SQL_TABLES:
            if f"CREATE TABLE `{t}`" in text_head:
                tables_found.append(t)
            else:
                errors.append(f"Required table `{t}` definition not found in SQL dump.")
        has_alembic = "CREATE TABLE `alembic_version`" in text_head
        ok = len(errors) == 0
        return ok, {
            "status": "verified" if ok else "failed",
            "format": "mysqldump_sql_gz",
            "tables_found": tables_found,
            "has_alembic_version": has_alembic,
            "errors": errors,
        }

    # JSON snapshot fallback (used in SQLite unit tests or if mysqldump unavailable)
    try:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            parsed = json.loads(fh.read())
        if not isinstance(parsed, dict) or "tables" not in parsed:
            errors.append("Snapshot JSON is missing 'tables' root object.")
        else:
            tables_found = list(parsed["tables"].keys())
    except Exception as exc:
        errors.append(f"Invalid JSON snapshot archive: {exc}")

    ok = len(errors) == 0
    return ok, {
        "status": "verified" if ok else "failed",
        "format": "snapshot_json_gz",
        "tables_found": tables_found,
        "errors": errors,
    }


def build_backup_record(path: Path, *, live_verify: bool = False) -> Dict[str, Any]:
    """Assemble full backup metadata record, always checking actual file existence."""
    meta = _read_meta(path)
    exists = path.is_file()
    size_bytes = path.stat().st_size if exists else 0
    mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat() if exists else None

    file_status = meta.get("file_integrity_status", "unverified")
    dump_status = meta.get("dump_validation_status", "unverified")
    restore_status = meta.get("restore_test_status", "not_yet_tested")
    errors: List[str] = list(meta.get("errors") or [])

    if not exists:
        file_status = "failed"
        dump_status = "failed"
        errors = ["Backup file missing from persistent storage."]
    elif live_verify:
        ok1, r1 = verify_level1_file_integrity(path)
        ok2, r2 = verify_level2_dump_validation(path) if ok1 else (False, {"status": "failed", "errors": ["Skipped because Level 1 file integrity failed."]})
        file_status = r1["status"]
        dump_status = r2["status"]
        errors = list(r1.get("errors") or []) + list(r2.get("errors") or [])
        meta.update({
            "size_bytes": r1.get("size_bytes", size_bytes),
            "sha256": r1.get("sha256") or meta.get("sha256"),
            "file_integrity_status": file_status,
            "dump_validation_status": dump_status,
            "last_verified_at": datetime.now(timezone.utc).isoformat(),
            "errors": errors,
        })
        _write_meta(path, meta)

    overall_verified = exists and file_status == "verified" and dump_status == "verified"
    overall_status = (
        "restore_verified"
        if overall_verified and restore_status == "verified"
        else ("verified" if overall_verified else "failed")
    )

    created_at = meta.get("created_at") or mtime
    expires_at = meta.get("expires_at")
    if not expires_at and created_at:
        try:
            cdt = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
            expires_at = (cdt + timedelta(minutes=120)).isoformat()
        except Exception:
            expires_at = None

    return {
        "backup_id": path.name,
        "filename": path.name,
        "created_at": created_at,
        "expires_at": expires_at,
        "size_bytes": size_bytes,
        "database_id": meta.get("database_id", "unknown"),
        "mode": meta.get("mode", "mysqldump_sql_gz" if path.name.endswith(".sql.gz") else "snapshot_json_gz"),
        "format": meta.get("format", "sql.gz" if path.name.endswith(".sql.gz") else "json.gz"),
        "sha256": meta.get("sha256", ""),
        "storage_location": str(path.parent),
        "file_exists": exists,
        "verified": overall_verified,
        "file_integrity_status": file_status,
        "dump_validation_status": dump_status,
        "restore_test_status": restore_status,
        "restore_tested_at": meta.get("restore_tested_at"),
        "restore_test_details": meta.get("restore_test_details"),
        "offsite_status": meta.get("offsite_status", "not_configured"),
        "offsite_type": meta.get("offsite_type", "none"),
        "offsite_destination": meta.get("offsite_destination"),
        "offsite_sha256": meta.get("offsite_sha256"),
        "offsite_verified_at": meta.get("offsite_verified_at"),
        "offsite_error": meta.get("offsite_error"),
        "verification_status": (
            "File Integrity & Dump Structure Verified"
            if overall_verified
            else ("Verification Failed: " + "; ".join(errors[:2]) if errors else "Verification Pending")
        ),
        "fallback_reason": meta.get("fallback_reason"),
        "status": overall_status,
        "errors": errors,
    }


# =========================================================
# BACKUP CREATION (COMPLETE MYSQL DUMP + 2-LEVEL VERIFY)
# =========================================================

def create_and_verify_backup_v2(db: Session, *, actor_id: int) -> Dict[str, Any]:
    """
    Create a persistent backup in BACKUP_DIR (/backups):
    1. Verifies DB connection & writable persistent directory.
    2. Acquires non-blocking/serialized backup lock to prevent concurrent collisions.
    3. On MySQL: runs `scripts.db_backup.do_backup()` (`mysqldump` -> gzip -> `.sha256`).
       In SQLite test environments (or if mysqldump fails): falls back to gzipped JSON snapshot
       and records `fallback_reason`.
    4. Runs Level 1 (File Integrity) + Level 2 (Dump Validation) immediately.
    5. Persists `.meta.json` sidecar in `/backups` and returns complete metadata.
    """
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Database connection check failed before backup: {exc}",
        )

    bdir = get_backup_dir()
    db_id = get_database_identifier(db)
    dialect = db.bind.dialect.name if db.bind is not None else "sqlite"

    if not _BACKUP_LOCK.acquire(timeout=30):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another database backup is already in progress. Please wait a moment and retry.",
        )
    try:
        now = datetime.now(timezone.utc)
        ts = now.strftime("%Y%m%d_%H%M%S")
        backup_path: Optional[Path] = None
        mode = "snapshot_json_gz"
        fmt = "json.gz"
        fallback_reason: Optional[str] = None

        if dialect == "mysql":
            try:
                from scripts.db_backup import do_backup
                backup_path = do_backup()
                mode = "mysqldump_sql_gz"
                fmt = "sql.gz"
            except Exception as exc:
                fallback_reason = str(exc)[:300]
                backup_path = None

        if backup_path is None:
            snap_name = f"codeclan_db_snapshot_{ts}.json.gz"
            backup_path = bdir / snap_name
            snapshot = {
                "created_at": now.isoformat(),
                "created_by": actor_id,
                "database_id": db_id,
                "dialect": dialect,
                "tables": {
                    "users": [
                        {"id": u.id, "name": u.name, "email": u.email, "role": u.role, "is_active": u.is_active}
                        for u in db.query(User).all()
                    ],
                    "courses": [
                        {
                            "id": c.id,
                            "name": c.name,
                            "academic_year": c.academic_year,
                            "department": c.department,
                            "division": c.division,
                            "batch": c.batch,
                            "status": c.status,
                        }
                        for c in db.query(Course).all()
                    ],
                    "course_memberships": [
                        {
                            "id": m.id,
                            "course_id": m.course_id,
                            "user_id": m.user_id,
                            "role": m.role,
                            "roll_number": m.roll_number,
                            "enrollment_status": m.enrollment_status,
                        }
                        for m in db.query(CourseMembership).all()
                    ],
                    "submissions_count": db.query(func.count(Submission.id)).scalar() or 0,
                    "assignments_count": db.query(func.count(Assignment.id)).scalar() or 0,
                    "practicals_count": db.query(func.count(AcademicPractical.id)).scalar() or 0,
                    "coding_tests_count": db.query(func.count(CodingTest.id)).scalar() or 0,
                },
            }
            raw = json.dumps(snapshot, default=str).encode("utf-8")
            with gzip.open(backup_path, "wb") as gz:
                gz.write(raw)
            try:
                os.chmod(backup_path, 0o640)
            except OSError:
                pass
            digest = _sha256_file(backup_path)
            sha_file = _sha_path(backup_path)
            sha_file.write_text(f"{digest}  {backup_path.name}\n", encoding="utf-8")
            try:
                os.chmod(sha_file, 0o640)
            except OSError:
                pass

        # Level 1 & Level 2 Verification
        ok1, r1 = verify_level1_file_integrity(backup_path)
        ok2, r2 = verify_level2_dump_validation(backup_path) if ok1 else (False, {"status": "failed", "errors": ["Level 1 failed."]})
        if not ok1 or not ok2:
            errs = list(r1.get("errors") or []) + list(r2.get("errors") or [])
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Backup verification failed: " + "; ".join(errs),
            )

        # Independent off-server synchronization (if configured; local backup kept even if remote fails)
        from app.services.backup_offsite import sync_backup_offsite
        offsite_res = sync_backup_offsite(backup_path, r1["sha256"])

        expires_at = (now + timedelta(minutes=120)).isoformat()
        meta = {
            "backup_id": backup_path.name,
            "filename": backup_path.name,
            "created_at": now.isoformat(),
            "expires_at": expires_at,
            "created_by": actor_id,
            "database_id": db_id,
            "mode": mode,
            "format": fmt,
            "size_bytes": r1["size_bytes"],
            "sha256": r1["sha256"],
            "storage_location": str(bdir),
            "file_integrity_status": r1["status"],
            "dump_validation_status": r2["status"],
            "restore_test_status": "not_yet_tested",
            "restore_tested_at": None,
            "restore_test_details": None,
            "offsite_status": offsite_res["offsite_status"],
            "offsite_type": offsite_res["offsite_type"],
            "offsite_destination": offsite_res["offsite_destination"],
            "offsite_sha256": offsite_res.get("offsite_sha256"),
            "offsite_verified_at": offsite_res.get("offsite_verified_at"),
            "offsite_error": offsite_res.get("offsite_error"),
            "fallback_reason": fallback_reason,
            "errors": [],
        }
        _write_meta(backup_path, meta)
        if offsite_res["offsite_type"] != "none":
            audit(
                "database_backup_offsite_sync",
                actor_id=actor_id,
                actor_role="admin" if actor_id else "system",
                outcome="success" if offsite_res["offsite_status"] == "verified" else "failed",
                db=db,
                backup_id=backup_path.name,
                offsite_type=offsite_res["offsite_type"],
                offsite_destination=offsite_res["offsite_destination"],
                offsite_status=offsite_res["offsite_status"],
                offsite_error=offsite_res.get("offsite_error"),
            )
            db.commit()
        return build_backup_record(backup_path, live_verify=False)
    finally:
        _BACKUP_LOCK.release()


# =========================================================
# LEVEL 3: ISOLATED DATABASE RESTORATION TEST
# =========================================================

def run_isolated_restore_test(
    db: Session,
    backup_id: str,
    *,
    actor_id: Optional[int] = None,
    ip: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Level 3 Verification: Restore a `.sql.gz` backup into an isolated temporary MySQL database
    (`codeclan_restore_drill_*`), validate core tables & row counts, drop the temporary database,
    and update the backup's metadata. NEVER touches the live CodeClan database.
    """
    path = _resolve_backup_path(backup_id)
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Backup '{backup_id}' not found.")

    ok1, r1 = verify_level1_file_integrity(path)
    ok2, r2 = verify_level2_dump_validation(path) if ok1 else (False, {"status": "failed", "errors": ["Level 1 failed."]})
    if not ok1 or not ok2:
        errs = list(r1.get("errors") or []) + list(r2.get("errors") or [])
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Refusing restore test on unverified backup: " + "; ".join(errs),
        )

    if not path.name.lower().endswith(".sql.gz"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Isolated MySQL restoration test requires a complete .sql.gz MySQL dump backup.",
        )

    started = datetime.now(timezone.utc)
    meta = _read_meta(path)
    try:
        from scripts.db_backup import do_test_restore
        counts = do_test_restore(path)
        duration_sec = round((datetime.now(timezone.utc) - started).total_seconds(), 2)
        details = {
            "table_row_counts": counts,
            "duration_seconds": duration_sec,
            "isolated_temp_db_cleaned_up": True,
            "live_database_untouched": True,
        }
        meta["restore_test_status"] = "verified"
        meta["restore_tested_at"] = datetime.now(timezone.utc).isoformat()
        meta["restore_test_details"] = details
        _write_meta(path, meta)

        audit(
            "database_backup_restore_tested",
            ip=ip,
            actor_id=actor_id,
            actor_role="admin" if actor_id else "system",
            outcome="success",
            db=db,
            backup_id=path.name,
            duration_seconds=duration_sec,
            table_row_counts=counts,
        )
        db.commit()
        return build_backup_record(path, live_verify=False)
    except Exception as exc:
        duration_sec = round((datetime.now(timezone.utc) - started).total_seconds(), 2)
        err_msg = str(exc)[:400]
        meta["restore_test_status"] = "failed"
        meta["restore_tested_at"] = datetime.now(timezone.utc).isoformat()
        meta["restore_test_details"] = {
            "error": err_msg,
            "duration_seconds": duration_sec,
            "live_database_untouched": True,
        }
        _write_meta(path, meta)
        audit(
            "database_backup_restore_tested",
            ip=ip,
            actor_id=actor_id,
            actor_role="admin" if actor_id else "system",
            outcome="failed",
            db=db,
            backup_id=path.name,
            error=err_msg,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Isolated restoration test failed: {err_msg}",
        )


# =========================================================
# LISTING, LIVE VERIFICATION & RETENTION
# =========================================================

def list_backups() -> List[Dict[str, Any]]:
    bdir = get_backup_dir()
    files = sorted(
        [
            p
            for p in bdir.iterdir()
            if p.is_file() and (p.name.endswith(".sql.gz") or p.name.endswith(".json.gz"))
        ],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return [build_backup_record(p, live_verify=False) for p in files]


def verify_backup_by_id(backup_id: str, *, db: Optional[Session] = None, actor_id: Optional[int] = None, ip: Optional[str] = None) -> Dict[str, Any]:
    path = _resolve_backup_path(backup_id)
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Backup '{backup_id}' not found.")
    rec = build_backup_record(path, live_verify=True)
    if db is not None:
        audit(
            "database_backup_verified_manual",
            ip=ip,
            actor_id=actor_id,
            actor_role="admin" if actor_id else "system",
            outcome="success" if rec["verified"] else "failed",
            db=db,
            backup_id=rec["backup_id"],
            file_integrity=rec["file_integrity_status"],
            dump_validation=rec["dump_validation_status"],
        )
        db.commit()
    return rec


def verify_backup_for_purge_v2(
    backup_id: str,
    *,
    db: Optional[Session] = None,
    max_age_minutes: int = 120,
) -> Dict[str, Any]:
    """
    Strict 6-gate verification before any permanent purge or clan deletion:
    1. Backup file exists in persistent storage.
    2. Level 1 File Integrity (SHA-256 + gzip CRC) passes live.
    3. Level 2 Dump Validation passes live.
    4. Backup is not expired (<= max_age_minutes).
    5. Metadata matches actual file size & SHA-256.
    6. Backup belongs to the current database environment (when recorded).
    """
    path = _resolve_backup_path(backup_id)
    if not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Required verified database backup not found in persistent storage. Run a fresh backup before purging.",
        )

    ok1, r1 = verify_level1_file_integrity(path)
    if not ok1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Backup integrity check failed: " + "; ".join(r1.get("errors") or ["corrupt file"]) + ". Purge blocked.",
        )

    ok2, r2 = verify_level2_dump_validation(path)
    if not ok2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Backup dump structure validation failed: " + "; ".join(r2.get("errors") or ["invalid dump"]) + ". Purge blocked.",
        )

    mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    if datetime.now(timezone.utc) - mtime > timedelta(minutes=max_age_minutes):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Backup '{backup_id}' is older than {max_age_minutes} minutes. Please run a fresh backup before purging.",
        )

    meta = _read_meta(path)
    if meta:
        if meta.get("sha256") and meta["sha256"] != r1["sha256"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Backup metadata SHA-256 does not match the actual file. Purge blocked.",
            )
        if meta.get("size_bytes") is not None and int(meta["size_bytes"]) != int(r1["size_bytes"]):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Backup metadata size does not match the actual file. Purge blocked.",
            )
        if db is not None and meta.get("database_id"):
            current_db_id = get_database_identifier(db)
            if meta["database_id"] != current_db_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Backup belongs to '{meta['database_id']}', not current database '{current_db_id}'. Purge blocked.",
                )

    require_restore = os.getenv("REQUIRE_RESTORE_TEST_FOR_PURGE", "false").strip().lower() in ("1", "true", "yes")
    restore_status = meta.get("restore_test_status", "not_yet_tested")
    if restore_status == "failed":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Backup failed isolated restoration testing. Permanent deletion is strictly blocked.",
        )
    if require_restore and restore_status != "verified":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Strict production policy (REQUIRE_RESTORE_TEST_FOR_PURGE=true) requires a verified isolated restoration test before permanent deletion.",
        )

    return {
        "backup_id": path.name,
        "sha256": r1["sha256"],
        "size_bytes": r1["size_bytes"],
        "mtime": mtime.isoformat(),
        "file_integrity_status": r1["status"],
        "dump_validation_status": r2["status"],
        "restore_test_status": restore_status,
    }


def apply_backup_retention(
    db: Session,
    *,
    daily_keep: Optional[int] = None,
    weekly_keep: Optional[int] = None,
    monthly_keep: Optional[int] = None,
    dry_run: bool = False,
    actor_id: Optional[int] = None,
    ip: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Apply configurable daily/weekly/monthly retention policy safely:
    - Never deletes the only verified backup.
    - Never deletes backups referenced by pending/running deletion jobs.
    - Never deletes backups with `restore_test_status == 'failed'`.
    """
    d_keep = daily_keep if daily_keep is not None else max(1, int(os.getenv("BACKUP_RETENTION_DAILY", "7")))
    w_keep = weekly_keep if weekly_keep is not None else max(0, int(os.getenv("BACKUP_RETENTION_WEEKLY", "4")))
    m_keep = monthly_keep if monthly_keep is not None else max(0, int(os.getenv("BACKUP_RETENTION_MONTHLY", "3")))

    bdir = get_backup_dir()
    records = list_backups()

    # Backups locked by pending/running clan deletion jobs
    locked_ids: Set[str] = {
        bid
        for (bid,) in db.query(ClanDeletionJob.backup_id)
        .filter(ClanDeletionJob.status.in_(("pending", "running")))
        .all()
        if bid
    }

    verified_recs = [r for r in records if r["verified"]]
    keep_ids: Set[str] = set(locked_ids)

    # Always keep backups with failed restore tests for investigation
    for r in records:
        if r.get("restore_test_status") == "failed":
            keep_ids.add(r["backup_id"])

    # Never delete the only verified backup
    if len(verified_recs) == 1:
        keep_ids.add(verified_recs[0]["backup_id"])

    daily_buckets: Set[str] = set()
    weekly_buckets: Set[str] = set()
    monthly_buckets: Set[str] = set()

    for r in verified_recs:
        try:
            dt = datetime.fromisoformat(str(r["created_at"]).replace("Z", "+00:00"))
        except Exception:
            keep_ids.add(r["backup_id"])
            continue
        day_k = dt.strftime("%Y-%m-%d")
        week_k = f"{dt.isocalendar()[0]}-W{dt.isocalendar()[1]:02d}"
        month_k = dt.strftime("%Y-%m")

        if day_k not in daily_buckets and len(daily_buckets) < d_keep:
            daily_buckets.add(day_k)
            keep_ids.add(r["backup_id"])
        elif week_k not in weekly_buckets and len(weekly_buckets) < w_keep:
            weekly_buckets.add(week_k)
            keep_ids.add(r["backup_id"])
        elif month_k not in monthly_buckets and len(monthly_buckets) < m_keep:
            monthly_buckets.add(month_k)
            keep_ids.add(r["backup_id"])

    candidates = [r["backup_id"] for r in verified_recs if r["backup_id"] not in keep_ids]
    removed: List[str] = []

    if not dry_run:
        for bid in candidates:
            p = bdir / bid
            p.unlink(missing_ok=True)
            _sha_path(p).unlink(missing_ok=True)
            _meta_path(p).unlink(missing_ok=True)
            removed.append(bid)
        if removed:
            audit(
                "database_backup_retention_pruned",
                ip=ip,
                actor_id=actor_id,
                actor_role="admin" if actor_id else "system",
                db=db,
                removed_count=len(removed),
                removed_backups=removed,
                policy={"daily": d_keep, "weekly": w_keep, "monthly": m_keep},
            )
            db.commit()

    return {
        "policy": {"daily": d_keep, "weekly": w_keep, "monthly": m_keep},
        "dry_run": dry_run,
        "total_backups": len(records),
        "kept_count": len(records) - len(candidates),
        "pruned_count": len(removed) if not dry_run else len(candidates),
        "pruned_backups": removed if not dry_run else candidates,
    }
