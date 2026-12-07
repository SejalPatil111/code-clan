"""
Abuse protection & rate limiting (sliding windows + failure lockouts).

Backend selection (Phase 10):
- Default (single-worker dev / college demo): fast in-memory store (zero extra infrastructure).
- Multi-worker production: set `REDIS_URL=redis://redis:6379/0` to share counters across
  `uvicorn --workers N` processes using Redis sorted sets / TTL keys.
- Graceful degradation: if Redis becomes unreachable at runtime, limiters automatically fall back
  to in-memory counters and log a single throttled warning (never crashing requests).

Client IP: `request.client.host` by default. Only set TRUST_PROXY_HEADERS=true when the app runs
behind a reverse proxy you control that overwrites X-Forwarded-For - otherwise clients can spoof it.
"""
from __future__ import annotations

from collections import defaultdict, deque
import logging
import os
import threading
import time
from typing import Any, Deque, Dict, List, Optional
import uuid

from fastapi import HTTPException, Request, status

logger = logging.getLogger("codeclan.ratelimit")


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
REDIS_KEY_PREFIX = os.getenv("REDIS_RATE_LIMIT_PREFIX", "codeclan:rl:").strip() or "codeclan:rl:"

_redis_client: Any = None
_redis_url_loaded: Optional[str] = None
_redis_lock = threading.Lock()
_last_redis_warn = 0.0
_registered_limiters: List[Any] = []


def get_redis_client() -> Any:
    """Return a cached Redis client when REDIS_URL is configured, else None."""
    global _redis_client, _redis_url_loaded
    url = os.getenv("REDIS_URL", "").strip()
    if not url:
        return None
    with _redis_lock:
        if _redis_client is not None and _redis_url_loaded == url:
            return _redis_client
        try:
            import redis
            client = redis.Redis.from_url(
                url,
                socket_connect_timeout=float(os.getenv("REDIS_TIMEOUT_SECONDS", "1.5")),
                socket_timeout=float(os.getenv("REDIS_TIMEOUT_SECONDS", "1.5")),
                decode_responses=True,
            )
            _redis_client = client
            _redis_url_loaded = url
            return client
        except Exception as exc:
            _warn_redis(exc)
            return None


def _warn_redis(exc: Exception) -> None:
    global _last_redis_warn
    now = time.monotonic()
    if now - _last_redis_warn > 30.0:
        _last_redis_warn = now
        logger.warning("redis_rate_limit_unavailable fallback=memory error_type=%s", type(exc).__name__)


def rate_limit_backend_info() -> dict:
    """Status summary for diagnostics (never exposes Redis credentials)."""
    url = os.getenv("REDIS_URL", "").strip()
    if not url:
        return {"backend": "memory", "redis_configured": False, "redis_healthy": False}
    client = get_redis_client()
    healthy = False
    if client is not None:
        try:
            healthy = bool(client.ping())
        except Exception as exc:
            _warn_redis(exc)
    return {
        "backend": "redis" if healthy else "memory_fallback",
        "redis_configured": True,
        "redis_healthy": healthy,
    }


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
    """Allow at most `limit` events per `window` seconds per key (Redis if configured, else memory)."""

    def __init__(self, limit: int, window: float, name: str = "win"):
        self.limit = limit
        self.window = window
        self.name = name
        self._events: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        _registered_limiters.append(self)

    def _rkey(self, key: str) -> str:
        return f"{REDIS_KEY_PREFIX}sw:{self.name}:{key}"

    def _prune(self, q: Deque[float], now: float) -> None:
        while q and q[0] <= now - self.window:
            q.popleft()

    def hit(self, key: str) -> Optional[int]:
        """Record an event. Returns None if allowed, else seconds until a slot frees up."""
        r = get_redis_client()
        if r is not None:
            try:
                now_wall = time.time()
                rkey = self._rkey(key)
                pipe = r.pipeline()
                pipe.zremrangebyscore(rkey, "-inf", now_wall - self.window)
                pipe.zcard(rkey)
                pipe.zrange(rkey, 0, 0, withscores=True)
                _, count, oldest = pipe.execute()
                if int(count) >= self.limit:
                    oldest_ts = oldest[0][1] if oldest else now_wall
                    return max(1, int(oldest_ts + self.window - now_wall) + 1)
                pipe = r.pipeline()
                pipe.zadd(rkey, {f"{now_wall}:{uuid.uuid4().hex[:8]}": now_wall})
                pipe.expire(rkey, max(1, int(self.window) + 2))
                pipe.execute()
                return None
            except Exception as exc:
                _warn_redis(exc)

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
        r = get_redis_client()
        if r is not None:
            try:
                r.delete(self._rkey(key))
            except Exception as exc:
                _warn_redis(exc)
        with self._lock:
            self._events.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()


class FailureLockout:
    """Count failures per key; once `limit` is reached within `window`, the key is locked."""

    def __init__(self, limit: int, window: float, lockout: float, name: str = "lock"):
        self.limit = limit
        self.window = window
        self.lockout = lockout
        self.name = name
        self._fails: Dict[str, Deque[float]] = defaultdict(deque)
        self._locked_until: Dict[str, float] = {}
        self._lock = threading.Lock()
        _registered_limiters.append(self)

    def _fkey(self, key: str) -> str:
        return f"{REDIS_KEY_PREFIX}fl:f:{self.name}:{key}"

    def _lkey(self, key: str) -> str:
        return f"{REDIS_KEY_PREFIX}fl:l:{self.name}:{key}"

    def remaining_lock(self, key: str) -> int:
        r = get_redis_client()
        if r is not None:
            try:
                ttl = r.ttl(self._lkey(key))
                return int(ttl) if ttl and ttl > 0 else 0
            except Exception as exc:
                _warn_redis(exc)
        now = time.monotonic()
        with self._lock:
            until = self._locked_until.get(key)
            if until and until > now:
                return int(until - now) + 1
            if until:
                del self._locked_until[key]
            return 0

    def fail(self, key: str) -> None:
        r = get_redis_client()
        if r is not None:
            try:
                now_wall = time.time()
                fkey = self._fkey(key)
                pipe = r.pipeline()
                pipe.zremrangebyscore(fkey, "-inf", now_wall - self.window)
                pipe.zadd(fkey, {f"{now_wall}:{uuid.uuid4().hex[:8]}": now_wall})
                pipe.zcard(fkey)
                pipe.expire(fkey, max(1, int(self.window) + 2))
                _, _, count, _ = pipe.execute()
                if int(count) >= self.limit:
                    r.setex(self._lkey(key), max(1, int(self.lockout)), "1")
                    r.delete(fkey)
                return
            except Exception as exc:
                _warn_redis(exc)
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
        r = get_redis_client()
        if r is not None:
            try:
                r.delete(self._fkey(key), self._lkey(key))
            except Exception as exc:
                _warn_redis(exc)
        with self._lock:
            self._fails.pop(key, None)
            self._locked_until.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._fails.clear()
            self._locked_until.clear()


login_ip_window = SlidingWindow(LOGIN_IP_LIMIT, 300, name="login_ip")
login_pair_lock = FailureLockout(LOGIN_FAIL_PAIR_LIMIT, LOGIN_LOCKOUT_SECONDS, LOGIN_LOCKOUT_SECONDS, name="login_pair")
login_email_lock = FailureLockout(LOGIN_FAIL_EMAIL_LIMIT, LOGIN_LOCKOUT_SECONDS, LOGIN_LOCKOUT_SECONDS, name="login_email")
register_ip_window = SlidingWindow(REGISTER_IP_LIMIT, 3600, name="register_ip")
register_claim_lock = FailureLockout(REGISTER_CLAIM_FAIL_LIMIT, LOGIN_LOCKOUT_SECONDS, LOGIN_LOCKOUT_SECONDS, name="register_claim")
submission_window = SlidingWindow(SUBMISSIONS_PER_MIN, 60, name="submission")


def reset_all() -> None:
    """Test helper: clear all registered in-memory limiters."""
    for obj in _registered_limiters:
        obj.clear()
