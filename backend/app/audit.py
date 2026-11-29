"""
Structured security audit log (JSON lines on stdout, logger `codeclan.audit`).

Records who did what to whom - never secrets: any field whose name suggests a password, token,
code or secret is dropped before writing.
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


def audit(
    event: str,
    *,
    ip: Optional[str] = None,
    actor_id: Optional[int] = None,
    actor_role: Optional[str] = None,
    target_id: Optional[int] = None,
    outcome: str = "success",
    **fields: Any,
) -> None:
    record = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "audit": event,
        "outcome": outcome,
        "ip": ip,
        "actor_id": actor_id,
        "actor_role": actor_role,
        "target_id": target_id,
        **_safe(fields),
    }
    logger.info(json.dumps({k: v for k, v in record.items() if v is not None}, default=str))
