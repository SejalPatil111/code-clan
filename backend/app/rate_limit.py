"""
In-memory abuse protection (sliding windows + failure lockouts).

State is per process: with `uvicorn --workers N` each worker keeps its own counters, so the
effective limit is up to N x the configured value. That is acceptable for a first deployment; use a
shared store (Redis) in front of or inside the app before scaling out horizontally.

Client IP: `request.client.host` by default. Only set TRUST_PROXY_HEADERS=true when the app runs
behind a reverse proxy you control that overwrites X-Forwarded-For - otherwise clients can spoof it.
"""

import os
import threading
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Optional

from fastapi import HTTPException, Request, status


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


# --- Tunables (all overridable via environment) -----------------------------------------------
LOGIN_IP_LIMIT = _int_env("LOGIN_IP_LIMIT_PER_5MIN", 30)  # attempts per IP / 5 min
LOGIN_FAIL_PAIR_LIMIT = _int_env("LOGIN_FAIL_LIMIT_PER_IP_EMAIL", 5)  # failures per (ip,email) / window
LOGIN_FAIL_EMAIL_LIMIT = _int_env("LOGIN_FAIL_LIMIT_PER_EMAIL", 25)  # failures per email, any IP / window
LOGIN_LOCKOUT_SECONDS = _int_env("LOGIN_LOCKOUT_SECONDS", 15 * 60)
REGISTER_IP_LIMIT = _int_env("REGISTER_IP_LIMIT_PER_HOUR", 10)
REGISTER_CLAIM_FAIL_LIMIT = _int_env("REGISTER_CLAIM_FAIL_LIMIT", 5)  # bad invite codes per (ip,email)
SUBMISSIONS_PER_MIN = _int_env("SUBMISSION_RATE_LIMIT_PER_MIN", 20)
MAX_UNFINISHED_SUBMISSIONS = _int_env("MAX_UNFINISHED_SUBMISSIONS_PER_USER", 8)


def client_ip(request: Request) -> str:
    if os.getenv("TRUST_PROXY_HEADERS", "").strip().lower() == "true":
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def too_many(detail: str, retry_after: int) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=detail,
        headers={"Retry-After": str(max(1, int(retry_after)))},
    )


class SlidingWindow:
    """Allow at most `limit` events per `window` seconds per key."""

    def __init__(self, limit: int, window: float):
        self.limit = limit
        self.window = window
        self._events: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, q: Deque[float], now: float) -> None:
        while q and q[0] <= now - self.window:
            q.popleft()

    def hit(self, key: str) -> Optional[int]:
        """Record an event. Returns None if allowed, else seconds until a slot frees up."""
        now = time.monotonic()
        with self._lock:
            q = self._events[key]
            self._prune(q, now)
            if len(q) >= self.limit:
                return int(q[0] + self.window - now) + 1
            q.append(now)
            if len(self._events) > 50_000:  # bound memory under key-spraying
                self._gc(now)
            return None

    def _gc(self, now: float) -> None:
        for k in [k for k, q in self._events.items() if not q or q[-1] <= now - self.window]:
            del self._events[k]

    def reset(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()


class FailureLockout:
    """Count failures per key; once `limit` is reached within `window`, the key is locked."""

    def __init__(self, limit: int, window: float, lockout: float):
        self.limit = limit
        self.window = window
        self.lockout = lockout
        self._fails: Dict[str, Deque[float]] = defaultdict(deque)
        self._locked_until: Dict[str, float] = {}
        self._lock = threading.Lock()

    def remaining_lock(self, key: str) -> int:
        now = time.monotonic()
        with self._lock:
            until = self._locked_until.get(key)
            if until and until > now:
                return int(until - now) + 1
            if until:
                del self._locked_until[key]
            return 0

    def fail(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._fails[key]
            while q and q[0] <= now - self.window:
                q.popleft()
            q.append(now)
            if len(q) >= self.limit:
                self._locked_until[key] = now + self.lockout
                q.clear()
            if len(self._fails) > 50_000:
                for k in [k for k, v in self._fails.items() if not v]:
                    del self._fails[k]

    def success(self, key: str) -> None:
        with self._lock:
            self._fails.pop(key, None)
            self._locked_until.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._fails.clear()
            self._locked_until.clear()


login_ip_window = SlidingWindow(LOGIN_IP_LIMIT, 300)
login_pair_lock = FailureLockout(LOGIN_FAIL_PAIR_LIMIT, LOGIN_LOCKOUT_SECONDS, LOGIN_LOCKOUT_SECONDS)
login_email_lock = FailureLockout(LOGIN_FAIL_EMAIL_LIMIT, LOGIN_LOCKOUT_SECONDS, LOGIN_LOCKOUT_SECONDS)
register_ip_window = SlidingWindow(REGISTER_IP_LIMIT, 3600)
register_claim_lock = FailureLockout(REGISTER_CLAIM_FAIL_LIMIT, LOGIN_LOCKOUT_SECONDS, LOGIN_LOCKOUT_SECONDS)
submission_window = SlidingWindow(SUBMISSIONS_PER_MIN, 60)


def reset_all() -> None:
    """Test helper."""
    for obj in (login_ip_window, login_pair_lock, login_email_lock, register_ip_window, register_claim_lock, submission_window):
        obj.clear()
