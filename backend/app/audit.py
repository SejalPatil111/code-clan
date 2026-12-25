"""
Structured security & administrative audit log:
1. Emits JSON lines to stdout (logger `codeclan.audit`).
2. Best-effort persists append-only rows to `audit_logs` in the database so Admins
   can inspect deletion history, roll number changes, backups, and content edits.

Never records secrets: any field whose name suggests a password, token, code or secret
is dropped before logging or persisting.
"""

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger("codeclan.audit")
if not logger.handlers:
    _h = logging.StreamHandler(sys.stdout)
    _h.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(_h)
    logger.setLevel(logging.INFO)

_FORBIDDEN_FRAGMENTS = ("password", "passwd", "token", "secret", "code", "hash", "authorization", "cookie")


def _safe(fields: dict) -> dict:
    return {k: v for k, v in fields.items() if not any(f in k.lower() for f in _FORBIDDEN_FRAGMENTS)}


def _persist_audit_row(
    event: str,
    *,
    ip: Optional[str],
    actor_id: Optional[int],
    actor_role: Optional[str],
    target_id: Optional[int],
    outcome: str,
    safe_fields: dict,
    db: Optional[Any] = None,
) -> None:
    """Append-only DB persistence using an independent short-lived session (or provided session)."""
    try:
        from app.database import SessionLocal
        from app.models import AuditLog

        own_session = db is None
        session = SessionLocal() if own_session else db
        try:
            session.add(
                AuditLog(
                    action=event[:80],
                    actor_id=actor_id,
                    actor_role=actor_role[:20] if actor_role else None,
                    target_id=int(target_id) if target_id is not None and str(target_id).isdigit() else None,
                    outcome=(outcome or "success")[:20],
                    ip=ip[:64] if ip else None,
                    details_json=json.dumps(safe_fields, default=str) if safe_fields else None,
                )
            )
            if own_session:
                session.commit()
            else:
                session.flush()
        finally:
            if own_session:
                session.close()
    except Exception:
        # Never break application requests if audit DB persistence is unavailable (e.g. unit tests)
        pass


def audit(
    event: str,
    *,
    ip: Optional[str] = None,
    actor_id: Optional[int] = None,
    actor_role: Optional[str] = None,
    target_id: Optional[int] = None,
    outcome: str = "success",
    persist: bool = True,
    db: Optional[Any] = None,
    **fields: Any,
) -> None:
    safe_fields = _safe(fields)
    record = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "audit": event,
        "outcome": outcome,
        "ip": ip,
        "actor_id": actor_id,
        "actor_role": actor_role,
        "target_id": target_id,
        **safe_fields,
    }
    logger.info(json.dumps({k: v for k, v in record.items() if v is not None}, default=str))
    if persist:
        _persist_audit_row(
            event,
            ip=ip,
            actor_id=actor_id,
            actor_role=actor_role,
            target_id=target_id,
            outcome=outcome,
            safe_fields=safe_fields,
            db=db,
        )
