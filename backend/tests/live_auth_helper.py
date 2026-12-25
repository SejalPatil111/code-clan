"""
Shared auth helper for live-stack integration tests.

Public `/auth/register` only creates Student accounts. When a live-stack test needs a Teacher
account, `provision_and_login_teacher` activates one through the real one-time invite flow:
  1. Login directly if the account already exists.
  2. Use `app.user_admin.issue_invite` when running inside the backend container.
  3. Fall back to `docker compose exec -T backend python -m scripts.manage_users invite ...`
     when invoked from the host machine.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.error
import urllib.request


def _http_json(api_base: str, method: str, path: str, body: dict | None = None, token: str | None = None) -> tuple[int, dict]:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(f"{api_base.rstrip('/')}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, {"detail": raw}


def _issue_invite_code(email: str, name: str, role: str = "teacher") -> str:
    # 1. Direct DB access ONLY when running inside the backend container (avoids hitting a
    #    host-side in-memory SQLite test engine from earlier pytest modules).
    if os.path.exists("/.dockerenv"):
        backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        if backend_dir not in sys.path:
            sys.path.insert(0, backend_dir)
        try:
            from app.database import SessionLocal
            from app.user_admin import issue_invite
        except ImportError:
            SessionLocal = None
            issue_invite = None

        if SessionLocal is not None and issue_invite is not None:
            db = SessionLocal()
            try:
                _, code, _ = issue_invite(db, email, role=role, name=name)
                return code
            finally:
                db.close()

    # 2. Host invocation via docker compose exec (provisions directly in the live stack DB)
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    proc = subprocess.run(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "backend",
            "python",
            "-m",
            "scripts.manage_users",
            "invite",
            "--email",
            email,
            "--name",
            name,
            "--role",
            role,
        ],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to issue teacher invite via docker compose: {proc.stderr.strip()}")
    for line in proc.stdout.splitlines():
        if line.startswith("  ") and line.strip():
            return line.strip()
    raise RuntimeError(f"Could not parse invite code from manage_users output:\n{proc.stdout}")


def provision_and_login_teacher(api_base: str, name: str, email: str, password: str) -> tuple[str, dict]:
    """Ensure a teacher account exists and return `(access_token, user)`."""
    code, data = _http_json(api_base, "POST", "/auth/login", {"email": email, "password": password})
    if code == 200:
        return data["access_token"], data["user"]

    invite_code = _issue_invite_code(email=email, name=name, role="teacher")
    code, data = _http_json(
        api_base,
        "POST",
        "/auth/register",
        {"name": name, "email": email, "password": password, "invite_code": invite_code},
    )
    if code not in (200, 201):
        raise RuntimeError(f"Teacher activation failed ({code}): {data}")
    if data.get("user", {}).get("role") != "teacher":
        raise RuntimeError(f"Expected activated account role='teacher', got: {data.get('user')}")
    return data["access_token"], data["user"]
