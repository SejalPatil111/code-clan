"""Timezone-Aware Automatic Daily Backup Scheduler.

Features:
- Runs daily automatic MySQL backups at configurable hour/minute in `BACKUP_SCHEDULE_TIMEZONE`
  (default: 02:00 Asia/Kolkata).
- Persists scheduler state in `/backups/.scheduler_state.json` on the persistent Docker volume.
- Recovers missed daily backups cleanly after container restarts or downtime.
- Runs Level 1 (File Integrity) + Level 2 (Dump Validation) automatically on every backup.
- Runs periodic Level 3 (Isolated Restoration Test) on configurable cadence (`BACKUP_RESTORE_TEST_INTERVAL_DAYS`, default 1).
- Syncs verified backups to configured independent off-server storage (if configured).
- Applies configured daily/weekly/monthly retention policy safely.
- Prevents overlapping backup jobs via `_SCHEDULER_RUN_LOCK`.
- Exposes status & success/failure notifications for the Admin Dashboard.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import threading
from typing import Any, Dict, Optional

try:
    import fcntl  # POSIX cross-process file locking (Linux production multi-worker safety)
except ImportError:
    fcntl = None  # type: ignore

try:
    from zoneinfo import ZoneInfo
except Exception:
    ZoneInfo = None  # type: ignore

from sqlalchemy.orm import Session

from app.audit import audit
from app.services.backup_manager import (
    apply_backup_retention,
    create_and_verify_backup_v2,
    get_backup_dir,
    run_isolated_restore_test,
)

logger = logging.getLogger("codeclan.backup_scheduler")

_SCHEDULER_STOP = threading.Event()
_SCHEDULER_THREAD: Optional[threading.Thread] = None
_SCHEDULER_RUN_LOCK = threading.Lock()


def _get_schedule_tz():
    tz_name = os.getenv("BACKUP_SCHEDULE_TIMEZONE", "Asia/Kolkata").strip() or "Asia/Kolkata"
    if ZoneInfo is not None:
        try:
            return ZoneInfo(tz_name), tz_name
        except Exception:
            pass
    return timezone(timedelta(hours=5, minutes=30)), "Asia/Kolkata"


def _schedule_config() -> Dict[str, Any]:
    tz, tz_name = _get_schedule_tz()
    hour = max(0, min(23, int(os.getenv("BACKUP_SCHEDULE_HOUR", "2"))))
    minute = max(0, min(59, int(os.getenv("BACKUP_SCHEDULE_MINUTE", "0"))))
    enabled = os.getenv("BACKUP_SCHEDULER_ENABLED", "true").strip().lower() in ("1", "true", "yes")
    restore_interval_days = max(0, int(os.getenv("BACKUP_RESTORE_TEST_INTERVAL_DAYS", "1")))
    return {
        "enabled": enabled,
        "timezone": tz_name,
        "tz_obj": tz,
        "hour": hour,
        "minute": minute,
        "restore_interval_days": restore_interval_days,
    }


def _state_file() -> Path:
    return get_backup_dir() / ".scheduler_state.json"


def _load_state() -> Dict[str, Any]:
    try:
        sf = _state_file()
        if sf.is_file():
            return json.loads(sf.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _save_state(state: Dict[str, Any]) -> None:
    try:
        sf = _state_file()
        sf.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
        try:
            os.chmod(sf, 0o640)
        except OSError:
            pass
    except Exception:
        logger.exception("Failed to persist backup scheduler state")


def _compute_next_run(now_local: datetime, hour: int, minute: int, already_ran_today: bool) -> datetime:
    candidate = now_local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if already_ran_today or now_local >= candidate:
        candidate = candidate + timedelta(days=1)
    return candidate


def get_scheduler_status() -> Dict[str, Any]:
    cfg = _schedule_config()
    state = _load_state()
    now_local = datetime.now(cfg["tz_obj"])
    today_str = now_local.strftime("%Y-%m-%d")
    ran_today = state.get("last_scheduled_run_date") == today_str
    next_run = _compute_next_run(now_local, cfg["hour"], cfg["minute"], ran_today)

    return {
        "enabled": cfg["enabled"],
        "running_now": _SCHEDULER_RUN_LOCK.locked(),
        "timezone": cfg["timezone"],
        "schedule_time": f"{cfg['hour']:02d}:{cfg['minute']:02d} {cfg['timezone']}",
        "restore_test_interval_days": cfg["restore_interval_days"],
        "last_scheduled_run_date": state.get("last_scheduled_run_date"),
        "last_run_at": state.get("last_run_at"),
        "last_run_status": state.get("last_run_status", "never_run"),
        "last_backup_id": state.get("last_backup_id"),
        "last_offsite_status": state.get("last_offsite_status"),
        "last_restore_test_status": state.get("last_restore_test_status"),
        "last_retention_pruned": state.get("last_retention_pruned", 0),
        "last_error": state.get("last_error"),
        "missed_run_recovered": bool(state.get("missed_run_recovered", False)),
        "next_scheduled_run": next_run.strftime("%d %b %Y, %I:%M %p ") + cfg["timezone"],
        "next_scheduled_run_iso": next_run.isoformat(),
    }


def _acquire_cross_process_lock():
    """Acquire a non-blocking cross-process lockfile in BACKUP_DIR (prevents duplicate runs under uvicorn --workers N)."""
    if fcntl is None:
        return None
    lock_path = get_backup_dir() / ".scheduler.lock"
    fh = open(lock_path, "a+")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fh
    except OSError:
        fh.close()
        return False


def _release_cross_process_lock(fh) -> None:
    if fh is None or fh is False or fcntl is None:
        return
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        fh.close()
    except OSError:
        pass


def run_scheduled_backup_cycle(
    db: Session,
    *,
    actor_id: Optional[int] = None,
    is_missed_recovery: bool = False,
    run_restore_test: Optional[bool] = None,
    skip_if_already_ran_today: bool = False,
) -> Dict[str, Any]:
    """Execute one full backup -> verify -> optional restore test -> retention cycle safely."""
    if not _SCHEDULER_RUN_LOCK.acquire(blocking=False):
        return {"status": "skipped_already_running"}

    proc_lock = _acquire_cross_process_lock()
    if proc_lock is False:
        _SCHEDULER_RUN_LOCK.release()
        return {"status": "skipped_already_running"}

    cfg = _schedule_config()
    now_local = datetime.now(cfg["tz_obj"])
    today_str = now_local.strftime("%Y-%m-%d")
    state = _load_state()
    if skip_if_already_ran_today and state.get("last_scheduled_run_date") == today_str:
        _release_cross_process_lock(proc_lock)
        _SCHEDULER_RUN_LOCK.release()
        return {"status": "skipped_already_ran_today"}

    try:
        backup = create_and_verify_backup_v2(db, actor_id=actor_id or 0)

        # Determine whether periodic Level 3 isolated restoration test is due
        should_test_restore = run_restore_test
        if should_test_restore is None:
            interval = cfg["restore_interval_days"]
            if interval <= 0 or not backup["filename"].endswith(".sql.gz"):
                should_test_restore = False
            else:
                last_rt = state.get("last_restore_test_at")
                if not last_rt:
                    should_test_restore = True
                else:
                    try:
                        last_dt = datetime.fromisoformat(str(last_rt).replace("Z", "+00:00"))
                        should_test_restore = (datetime.now(timezone.utc) - last_dt) >= timedelta(days=interval)
                    except Exception:
                        should_test_restore = True

        restore_status = backup.get("restore_test_status", "not_yet_tested")
        if should_test_restore and backup["filename"].endswith(".sql.gz"):
            try:
                rt_rec = run_isolated_restore_test(db, backup["backup_id"], actor_id=actor_id)
                restore_status = rt_rec.get("restore_test_status", "verified")
                state["last_restore_test_at"] = datetime.now(timezone.utc).isoformat()
            except Exception as exc:
                restore_status = "failed"
                logger.warning("Scheduled restore test failed for %s: %s", backup["backup_id"], exc)

        retention = apply_backup_retention(db, dry_run=False, actor_id=actor_id)

        state.update({
            "last_scheduled_run_date": today_str,
            "last_run_at": datetime.now(timezone.utc).isoformat(),
            "last_run_status": "success",
            "last_backup_id": backup["backup_id"],
            "last_offsite_status": backup.get("offsite_status", "not_configured"),
            "last_restore_test_status": restore_status,
            "last_retention_pruned": retention.get("pruned_count", 0),
            "last_error": None,
            "missed_run_recovered": is_missed_recovery,
        })
        _save_state(state)

        audit(
            "database_backup_scheduled_run",
            actor_id=actor_id,
            actor_role="admin" if actor_id else "system",
            outcome="success",
            db=db,
            backup_id=backup["backup_id"],
            offsite_status=backup.get("offsite_status"),
            restore_test_status=restore_status,
            pruned_count=retention.get("pruned_count", 0),
            missed_run_recovered=is_missed_recovery,
        )
        db.commit()
        return {
            "status": "success",
            "backup": backup,
            "restore_test_status": restore_status,
            "retention": retention,
            "missed_run_recovered": is_missed_recovery,
        }
    except Exception as exc:
        err_msg = str(exc)[:400]
        state.update({
            "last_run_at": datetime.now(timezone.utc).isoformat(),
            "last_run_status": "failed",
            "last_error": err_msg,
        })
        _save_state(state)
        try:
            audit(
                "database_backup_scheduled_run",
                actor_id=actor_id,
                actor_role="admin" if actor_id else "system",
                outcome="failed",
                db=db,
                error=err_msg,
            )
            db.commit()
        except Exception:
            db.rollback()
        logger.exception("Scheduled backup cycle failed")
        return {"status": "failed", "error": err_msg}
    finally:
        _release_cross_process_lock(proc_lock)
        _SCHEDULER_RUN_LOCK.release()


def _scheduler_loop() -> None:
    from app.database import SessionLocal

    while not _SCHEDULER_STOP.is_set():
        try:
            cfg = _schedule_config()
            if cfg["enabled"]:
                now_local = datetime.now(cfg["tz_obj"])
                today_str = now_local.strftime("%Y-%m-%d")
                scheduled_today = now_local.replace(
                    hour=cfg["hour"], minute=cfg["minute"], second=0, microsecond=0
                )
                state = _load_state()
                last_date = state.get("last_scheduled_run_date")

                if now_local >= scheduled_today and last_date != today_str:
                    # If we're more than 10 minutes past the scheduled window, mark as missed-run recovery
                    is_missed = (now_local - scheduled_today) > timedelta(minutes=10)
                    db = SessionLocal()
                    try:
                        run_scheduled_backup_cycle(db, is_missed_recovery=is_missed, skip_if_already_ran_today=True)
                    finally:
                        db.close()
        except Exception:
            logger.exception("Backup scheduler loop tick failed")
        _SCHEDULER_STOP.wait(60)


def start_backup_scheduler() -> None:
    global _SCHEDULER_THREAD
    cfg = _schedule_config()
    if not cfg["enabled"]:
        return
    if _SCHEDULER_THREAD is not None and _SCHEDULER_THREAD.is_alive():
        return
    _SCHEDULER_STOP.clear()
    _SCHEDULER_THREAD = threading.Thread(
        target=_scheduler_loop,
        name="codeclan-backup-scheduler",
        daemon=True,
    )
    _SCHEDULER_THREAD.start()
    logger.info(
        "Started daily backup scheduler (%02d:%02d %s, restore_test_interval=%sd).",
        cfg["hour"],
        cfg["minute"],
        cfg["timezone"],
        cfg["restore_interval_days"],
    )


def stop_backup_scheduler() -> None:
    _SCHEDULER_STOP.set()
