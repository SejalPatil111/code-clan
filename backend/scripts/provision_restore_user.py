"""Provision a dedicated least-privilege MySQL account for isolated Level-3 restore drills.

Grants privileges STRICTLY on temporary databases matching `codeclan_restore_drill_%.*`.
The restore account receives ZERO privileges on the live `codeclan` database and
cannot read, modify, or drop live tables.

Usage:
    python scripts/provision_restore_user.py
"""
from __future__ import annotations

import getpass
import os
from pathlib import Path
import re
import subprocess
import sys

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from dotenv import load_dotenv
from sqlalchemy.engine import make_url

load_dotenv()

USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,32}$")


def provision_restore_user() -> dict:
    raw_url = os.getenv("DATABASE_URL", "").strip()
    if not raw_url:
        raise RuntimeError("DATABASE_URL is not set.")
    url = make_url(raw_url)
    if not url.drivername.startswith("mysql"):
        raise RuntimeError("DATABASE_URL must point to MySQL.")

    restore_user = os.getenv("BACKUP_RESTORE_USER", "codeclan_restore_tester").strip() or "codeclan_restore_tester"
    restore_pass = os.getenv("BACKUP_RESTORE_PASSWORD", "").strip()
    root_pass = os.getenv("MYSQL_ROOT_PASSWORD", "").strip()
    if not root_pass and sys.stdin.isatty():
        root_pass = getpass.getpass("MySQL root password (one-time, not stored in backend env): ").strip()

    if not USERNAME_RE.match(restore_user) or restore_user.lower() == "root":
        raise RuntimeError("BACKUP_RESTORE_USER must be a non-root alphanumeric/underscore name (3-32 chars).")
    if len(restore_pass) < 12:
        raise RuntimeError("BACKUP_RESTORE_PASSWORD must be at least 12 characters.")
    if not root_pass:
        raise RuntimeError(
            "MYSQL_ROOT_PASSWORD is required once to provision the least-privilege restore user. "
            "Pass it via `-e MYSQL_ROOT_PASSWORD=...` or run interactively with a TTY."
        )

    # Escape single quotes safely for SQL literal
    safe_pass = restore_pass.replace("\\", "\\\\").replace("'", "\\'")
    sql = (
        f"CREATE USER IF NOT EXISTS '{restore_user}'@'%' IDENTIFIED BY '{safe_pass}';\n"
        f"ALTER USER '{restore_user}'@'%' IDENTIFIED BY '{safe_pass}';\n"
        f"REVOKE ALL PRIVILEGES, GRANT OPTION FROM '{restore_user}'@'%';\n"
        f"GRANT CREATE, DROP, ALTER, INDEX, INSERT, SELECT, UPDATE, DELETE, "
        f"CREATE ROUTINE, ALTER ROUTINE, TRIGGER, EVENT, REFERENCES, LOCK TABLES, CREATE TEMPORARY TABLES "
        f"ON `codeclan_restore_drill_%`.* TO '{restore_user}'@'%';\n"
        f"FLUSH PRIVILEGES;\n"
    )

    from scripts.db_backup import _find_binary, _mysql_extra_flags

    exe = _find_binary("mysql", "MYSQL_PATH")
    extra_flags = _mysql_extra_flags(exe)
    cmd = [exe, "-h", url.host or "127.0.0.1", "-P", str(url.port or 3306), "-u", "root", *extra_flags]
    env = dict(os.environ)
    env["MYSQL_PWD"] = root_pass

    res = subprocess.run(cmd, input=sql, capture_output=True, text=True, env=env, timeout=30)
    if res.returncode != 0:
        raise RuntimeError(f"Failed to provision restore user (exit {res.returncode}): {res.stderr.strip()[:400]}")

    return {
        "restore_user": restore_user,
        "scope": "codeclan_restore_drill_%.*",
        "live_db_access": "none",
        "status": "provisioned",
    }


if __name__ == "__main__":
    try:
        out = provision_restore_user()
        print(f"OK provisioned least-privilege restore user: {out['restore_user']} (scope: {out['scope']})")
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
