"""Phase 10: Optional Redis rate-limit backend + graceful fallback to memory."""
from app import rate_limit


class _FakePipeline:
    def __init__(self, store):
        self.store = store
        self.ops = []

    def zremrangebyscore(self, key, min_s, max_s):
        self.ops.append(("zrem", key, max_s))
        return self

    def zcard(self, key):
        self.ops.append(("zcard", key))
        return self

    def zrange(self, key, start, end, withscores=False):
        self.ops.append(("zrange", key, withscores))
        return self

    def zadd(self, key, mapping):
        self.ops.append(("zadd", key, mapping))
        return self

    def expire(self, key, ttl):
        self.ops.append(("expire", key, ttl))
        return self

    def execute(self):
        out = []
        for op in self.ops:
            kind = op[0]
            if kind == "zrem":
                _, k, cutoff = op
                z = self.store.zsets.setdefault(k, {})
                for m in [m for m, sc in z.items() if sc <= cutoff]:
                    del z[m]
                out.append(0)
            elif kind == "zcard":
                out.append(len(self.store.zsets.get(op[1], {})))
            elif kind == "zrange":
                z = sorted(self.store.zsets.get(op[1], {}).items(), key=lambda x: x[1])
                out.append(z[:1] if op[2] else [m for m, _ in z[:1]])
            elif kind == "zadd":
                z = self.store.zsets.setdefault(op[1], {})
                z.update(op[2])
                out.append(len(op[2]))
            elif kind == "expire":
                out.append(True)
        return out


class _FakeRedis:
    def __init__(self):
        self.zsets = {}
        self.locks = {}

    def pipeline(self):
        return _FakePipeline(self)

    def setex(self, key, ttl, val):
        self.locks[key] = ttl

    def ttl(self, key):
        return self.locks.get(key, -2)

    def delete(self, *keys):
        for k in keys:
            self.zsets.pop(k, None)
            self.locks.pop(k, None)

    def ping(self):
        return True


class _BrokenRedis:
    def pipeline(self):
        raise ConnectionError("redis down")

    def ttl(self, key):
        raise ConnectionError("redis down")

    def delete(self, *keys):
        raise ConnectionError("redis down")

    def ping(self):
        raise ConnectionError("redis down")


def test_redis_sliding_window_and_lockout(monkeypatch):
    fake = _FakeRedis()
    monkeypatch.setattr(rate_limit, "get_redis_client", lambda: fake)

    w = rate_limit.SlidingWindow(2, 60, name="t_sw")
    assert w.hit("u1") is None
    assert w.hit("u1") is None
    assert w.hit("u1") >= 1
    assert w.hit("u2") is None  # independent per user

    lk = rate_limit.FailureLockout(2, 60, 120, name="t_fl")
    assert lk.remaining_lock("a") == 0
    lk.fail("a")
    assert lk.remaining_lock("a") == 0
    lk.fail("a")
    assert lk.remaining_lock("a") == 120
    lk.success("a")
    assert lk.remaining_lock("a") == 0


def test_redis_unavailable_falls_back_gracefully_to_memory(monkeypatch):
    monkeypatch.setattr(rate_limit, "get_redis_client", lambda: _BrokenRedis())
    w = rate_limit.SlidingWindow(2, 60, name="t_fallback")
    assert w.hit("k") is None
    assert w.hit("k") is None
    assert w.hit("k") >= 1  # in-memory fallback still enforces limit!
