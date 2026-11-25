"""Secret management tests: production fail-closed behaviour + separate Grader RPC token."""

import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from .conftest import BACKEND_DIR

STRONG_A = "Zk3q9XvT7mLp2RwY8nBc5HdJ1sFa6UeG4oIt0VyQ"  # synthetic test values only
STRONG_B = "Mw8e2HnR5tYb7KcL1xPq9VdZ3gSa6UoF4jIi0TuE"



def _clean_env() -> dict:
    """Subprocess env with every secret-related variable blanked.

    Blank (not removed) on purpose: app/database.py calls load_dotenv(), which would otherwise
    pull the developer's real backend/.env values into the subprocess. dotenv never overrides
    variables that are already present, and the app treats blank values as "unset".
    """
    env = dict(os.environ)
    for k in ("SECRET_KEY", "GRADER_INTERNAL_TOKEN", "EXECUTION_ENV", "APP_ENV", "ALLOW_INSECURE_DEV_SECRETS", "GRADER_URL"):
        env[k] = ""
    return env

def _import_in_subprocess(module: str, env_overrides: dict):
    """Import `module` in a clean interpreter with the given environment; return (rc, stderr)."""
    env = _clean_env()
    env.update({"DATABASE_URL": "sqlite://", "SQL_ECHO": "false", "PYTHONPATH": BACKEND_DIR})
    env.update(env_overrides)
    proc = subprocess.run(
        [sys.executable, "-c", f"import {module}"], cwd=BACKEND_DIR, env=env, capture_output=True, text=True, timeout=120
    )
    return proc.returncode, proc.stderr


PROD = {"EXECUTION_ENV": "production"}


@pytest.mark.parametrize("module", ["app.auth", "app.grading.worker"])
@pytest.mark.parametrize(
    "overrides",
    [
        {},  # nothing set
        {"SECRET_KEY": "code-clan-dev-secret-change-me", "GRADER_INTERNAL_TOKEN": "code-clan-dev-secret-change-me"},
        {"SECRET_KEY": "change-me-to-a-long-random-string", "GRADER_INTERNAL_TOKEN": "change-me-to-a-different-long-random-string"},
        {"SECRET_KEY": "short", "GRADER_INTERNAL_TOKEN": "short"},
    ],
    ids=["unset", "legacy-default", "env-example-placeholder", "too-short"],
)
def test_production_refuses_default_or_placeholder_secrets(module, overrides):
    rc, err = _import_in_subprocess(module, {**PROD, **overrides})
    assert rc != 0
    assert "RuntimeError" in err
    # The (synthetic) secret value must never be echoed in the error.
    for v in overrides.values():
        if len(v) > 8:
            assert v not in err


def test_production_via_app_env_also_enforced():
    rc, err = _import_in_subprocess("app.auth", {"APP_ENV": "production"})
    assert rc != 0 and "SECRET_KEY" in err


def test_production_starts_with_valid_configured_secrets():
    for module in ("app.auth", "app.grading.worker"):
        rc, err = _import_in_subprocess(module, {**PROD, "SECRET_KEY": STRONG_A, "GRADER_INTERNAL_TOKEN": STRONG_B})
        assert rc == 0, err


def test_grader_does_not_require_user_signing_secret():
    rc, err = _import_in_subprocess("app.grading.worker", {**PROD, "GRADER_INTERNAL_TOKEN": STRONG_B})
    assert rc == 0, err


def test_production_rejects_reusing_secret_key_as_internal_token():
    from app.secrets_config import assert_distinct_in_production

    os.environ["EXECUTION_ENV"] = "production"
    try:
        with pytest.raises(RuntimeError):
            assert_distinct_in_production(STRONG_A, STRONG_A)
        assert_distinct_in_production(STRONG_A, STRONG_B)  # distinct values are fine
    finally:
        os.environ["EXECUTION_ENV"] = "development"


def test_production_backend_main_rejects_shared_secret():
    rc, err = _import_in_subprocess("main", {**PROD, "SECRET_KEY": STRONG_A, "GRADER_INTERNAL_TOKEN": STRONG_A})
    assert rc != 0 and "different" in err


def test_development_without_secrets_gets_random_not_hardcoded_value():
    code = (
        "import app.auth as a, app.secrets_config as s;"
        "assert a.SECRET_KEY != 'code-clan-dev-secret-change-me';"
        "assert len(a.SECRET_KEY) >= 32;"
        "assert a.SECRET_KEY != s.load_grader_internal_token()"
    )
    env = _clean_env()
    env.update({"DATABASE_URL": "sqlite://", "SQL_ECHO": "false", "PYTHONPATH": BACKEND_DIR})
    proc = subprocess.run([sys.executable, "-c", code], cwd=BACKEND_DIR, env=env, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr


def test_insecure_dev_values_are_ignored_in_production():
    from app import secrets_config as sc

    assert sc.secret_problem("dev-only-grader-token-not-for-production") is not None
    assert sc.secret_problem("code-clan-dev-secret-change-me") is not None
    assert sc.secret_problem(STRONG_A) is None


# ------------------------------------------------- Backend <-> Grader RPC auth

def test_internal_token_is_independent_from_signing_key():
    import main
    from app.auth import SECRET_KEY
    from app.grading import worker

    assert worker.INTERNAL_TOKEN == main.INTERNAL_TOKEN
    assert worker.INTERNAL_TOKEN != SECRET_KEY


def test_backend_sends_internal_token_not_signing_key(client, world, monkeypatch):
    import main
    from app.auth import SECRET_KEY
    from .conftest import auth

    seen = {}

    class _Resp:
        def read(self):
            return json.dumps({"active_runtime": "runsc", "security_mode": "OK"}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=0):
        seen["headers"] = {k.lower(): v for k, v in req.header_items()}
        return _Resp()

    monkeypatch.setattr(main, "GRADER_URL", "http://grader.invalid:8090")
    monkeypatch.setattr(main.urllib.request, "urlopen", fake_urlopen)
    r = client.get("/execution/security-status", headers=auth(world["ids"]["teacher"]))
    assert r.status_code == 200
    assert seen["headers"]["x-internal-token"] == main.INTERNAL_TOKEN
    assert seen["headers"]["x-internal-token"] != SECRET_KEY


@pytest.fixture()
def grader_server(monkeypatch):
    from app.grading import worker

    class _Status:
        blocked = False

        def to_dict(self):
            return {"active_runtime": "fake", "blocked": False}

    class _Exec:
        def get_runtime_status(self):
            return _Status()

    monkeypatch.setattr(worker, "_get_executor", lambda: _Exec())
    monkeypatch.setattr(worker, "list_active_sandbox_containers", lambda: [])
    monkeypatch.setattr(worker, "execute_sample_cases", lambda **kw: {"ok": True})
    server = ThreadingHTTPServer(("127.0.0.1", 0), worker._InternalGraderHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _call(url, token=None, method="GET", body=None):
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["X-Internal-Token"] = token
    req = urllib.request.Request(url, headers=headers, method=method, data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_grader_accepts_internal_token_and_rejects_everything_else(grader_server):
    import main
    from app.auth import SECRET_KEY

    ok_body = {"problem_id": 1, "language": "python", "code": "print(1)", "public_test_cases": []}
    for path, method, body in (("/internal/runtime-status", "GET", None), ("/internal/run-samples", "POST", ok_body)):
        assert _call(grader_server + path, main.INTERNAL_TOKEN, method, body) == 200
        assert _call(grader_server + path, SECRET_KEY, method, body) == 403  # user signing key is NOT accepted
        assert _call(grader_server + path, None, method, body) == 403
        assert _call(grader_server + path, "", method, body) == 403
        assert _call(grader_server + path, "wrong-token", method, body) == 403
