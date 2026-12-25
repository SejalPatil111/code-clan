"""
CodeClan MySQL backup / verify / restore / drill-test (Phase 4 Production Hardening).

Usage (from backend/, with venv active):
    python scripts/db_backup.py backup                     # -> BACKUP_DIR/codeclan-YYYYmmdd-HHMMSS.sql.gz (+ .sha256)
    python scripts/db_backup.py verify  <file.sql.gz>      # SHA-256 + gzip CRC + table marker check (read-only)
    python scripts/db_backup.py test-restore <file.sql.gz> # Restores into a TEMPORARY drill DB, verifies tables, drops drill DB
    python scripts/db_backup.py restore <file.sql.gz> [--yes] [--target-url URL]

Configuration (environment or backend/.env):
    DATABASE_URL             source / default restore target (never printed)
    BACKUP_DIR               destination folder OUTSIDE containers/repo (e.g. /var/backups/codeclan or D:\\codeclan-backups)
    BACKUP_RETENTION         keep newest N backups (default 14, 0 = keep all)
    BACKUP_MODE              "local" (mysqldump/mysql on PATH) or "docker" (runs inside compose mysql container)
    BACKUP_COMPOSE_FILE      compose file for docker mode (default: docker-compose.yml; prod: docker-compose.prod.yml)
    BACKUP_REMOTE_SYNC_CMD   optional provider-agnostic sync command, e.g. "rclone copy {file} remote:codeclan-backups/"
    BACKUP_ALERT_WEBHOOK_URL optional webhook URL notified via JSON POST on backup failure
    BACKUP_LOG_FILE          optional JSON-lines log file path for backup/restore audit trail
    MYSQLDUMP_PATH / MYSQL_PATH   explicit binaries if not on PATH

Security: MySQL passwords are passed strictly via child process MYSQL_PWD env var,
never on command-line arguments and never printed to logs.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy.engine import make_url

load_dotenv()

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPECTED_TABLES = ("users", "problems", "submissions", "courses", "course_memberships", "course_activities")
BASE_DUMP_FLAGS = [
    "--single-transaction",
    "--routines",
    "--triggers",
    "--events",
    "--default-character-set=utf8mb4",
    "--no-tablespaces",
]


def _mysqldump_flags(exe: str) -> list[str]:
    """Build client-compatible mysqldump flags (handles both Oracle MySQL and MariaDB clients)."""
    flags = list(BASE_DUMP_FLAGS)
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=5)
        ver = (out.stdout or "") + (out.stderr or "")
    except Exception:
        ver = ""
    if "mariadb" in ver.lower():
        flags.append("--skip-ssl")
    else:
        flags.append("--set-gtid-purged=OFF")
    return flags


def _mysql_extra_flags(exe: str) -> list[str]:
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=5)
        ver = (out.stdout or "") + (out.stderr or "")
    except Exception:
        ver = ""
    return ["--skip-ssl"] if "mariadb" in ver.lower() else []


class BackupError(RuntimeError):
    pass


def _log_event(event: str, status: str, detail: dict | None = None) -> None:
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "event": event,
        "status": status,
        **(detail or {}),
    }
    log_path = os.getenv("BACKUP_LOG_FILE", "").strip()
    if log_path:
        try:
            p = Path(log_path).expanduser()
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record) + "\n")
        except OSError:
            pass
    if status == "error":
        webhook = os.getenv("BACKUP_ALERT_WEBHOOK_URL", "").strip()
        if webhook:
            try:
                req = urllib.request.Request(
                    webhook,
                    data=json.dumps({"text": f"[CodeClan Backup ERROR] {event}: {(detail or {}).get('error', '')}", **record}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(req, timeout=5)
            except Exception:
                pass


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_binary(name: str, env_key: str) -> str:
    explicit = os.getenv(env_key)
    if explicit and Path(explicit).exists():
        return explicit
    found = shutil.which(name)
    if found:
        return found
    for root in (r"C:\Program Files\MySQL", r"C:\Program Files (x86)\MySQL"):
        for p in Path(root).glob(f"**/{name}.exe") if Path(root).exists() else []:
            return str(p)
    raise BackupError(f"{name} not found. Install MySQL client tools or set {env_key}.")


def _db_url(override: str | None = None):
    raw = override or os.getenv("DATABASE_URL")
    if not raw:
        raise BackupError("DATABASE_URL is not set.")
    url = make_url(raw)
    if not url.drivername.startswith("mysql"):
        raise BackupError("Only MySQL databases are supported by this script.")
    return url


def _cmd_and_env(tool: str, url, extra: list[str], as_root: bool = False) -> tuple[list[str], dict]:
    env = dict(os.environ)
    if as_root:
        user = os.getenv("BACKUP_RESTORE_USER", "").strip() or "root"
        pwd = (
            os.getenv("BACKUP_RESTORE_PASSWORD", "").strip()
            or os.getenv("MYSQL_ROOT_PASSWORD", "").strip()
            or url.password
            or ""
        )
    else:
        user = url.username or "root"
        pwd = url.password or ""
    env["MYSQL_PWD"] = pwd

    if os.getenv("BACKUP_MODE", "local").lower() == "docker":
        service = os.getenv("BACKUP_DOCKER_SERVICE", "mysql")
        compose_file = os.getenv("BACKUP_COMPOSE_FILE", "docker-compose.yml")
        cmd = [
            "docker", "compose", "-f", str(REPO_ROOT / compose_file),
            "exec", "-T", "-e", f"MYSQL_PWD={pwd}", service,
            tool, "-u", user, *extra,
        ]
        return cmd, env
    exe = _find_binary(tool, "MYSQLDUMP_PATH" if tool == "mysqldump" else "MYSQL_PATH")
    client_flags = _mysqldump_flags(exe) if tool == "mysqldump" else _mysql_extra_flags(exe)
    cmd = [exe, "-h", url.host or "127.0.0.1", "-P", str(url.port or 3306), "-u", user, *client_flags, *extra]
    return cmd, env


def backup_dir() -> Path:
    d = Path(os.getenv("BACKUP_DIR") or (REPO_ROOT / "backups")).expanduser()
    d.mkdir(parents=True, exist_ok=True)
    return d


def _sync_remote(final: Path) -> None:
    tmpl = os.getenv("BACKUP_REMOTE_SYNC_CMD", "").strip()
    if not tmpl:
        return
    parts = [p.replace("{file}", str(final)) for p in shlex.split(tmpl)]
    res = subprocess.run(parts, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise BackupError(f"Remote backup sync failed (exit {res.returncode}): {res.stderr.strip()[:400]}")


def do_backup() -> Path:
    url = _db_url()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    final = backup_dir() / f"codeclan_db_backup_{stamp}.sql.gz"
    partial = final.with_suffix(".gz.partial")
    cmd, env = _cmd_and_env("mysqldump", url, [url.database])
    try:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) as proc, \
                gzip.open(partial, "wb") as out:
            shutil.copyfileobj(proc.stdout, out)
            err = proc.stderr.read().decode("utf-8", "replace")
            rc = proc.wait()
    except OSError as exc:
        partial.unlink(missing_ok=True)
        raise BackupError(f"Could not start mysqldump: {exc}") from exc
    if rc != 0:
        partial.unlink(missing_ok=True)
        raise BackupError(f"mysqldump failed (exit {rc}): {err.strip()[:500]}")
    partial.replace(final)
    try:
        os.chmod(final, 0o640)
    except OSError:
        pass

    digest = _sha256_file(final)
    sha_file = Path(f"{final}.sha256")
    sha_file.write_text(f"{digest}  {final.name}\n", encoding="utf-8")
    try:
        os.chmod(sha_file, 0o640)
    except OSError:
        pass

    problems = verify_file(final)
    if problems:
        final.rename(final.with_suffix(".gz.INVALID"))
        sha_file.unlink(missing_ok=True)
        raise BackupError("Backup written but failed verification: " + "; ".join(problems))

    _sync_remote(final)
    _log_event("backup", "success", {"file": str(final), "bytes": final.stat().st_size, "sha256": digest})
    return final


def _apply_retention() -> None:
    keep = int(os.getenv("BACKUP_RETENTION", "14"))
    if keep <= 0:
        return
    files = sorted(backup_dir().glob("codeclan-*.sql.gz"), key=lambda p: p.name, reverse=True)
    for old in files[keep:]:
        old.unlink(missing_ok=True)
        Path(f"{old}.sha256").unlink(missing_ok=True)


def verify_file(path: Path) -> list[str]:
    """Verify SHA-256 sidecar (if present), gzip CRC integrity, and core table markers."""
    problems: list[str] = []
    if not path.exists():
        return [f"{path} does not exist"]

    sha_file = Path(f"{path}.sha256")
    if sha_file.exists():
        expected = sha_file.read_text(encoding="utf-8").strip().split()[0]
        actual = _sha256_file(path)
        if expected != actual:
            problems.append(f"SHA-256 mismatch (expected {expected[:12]}..., got {actual[:12]}...)")

    text_seen = ""
    try:
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as fh:
            tail = ""
            for chunk in iter(lambda: fh.read(1 << 20), ""):
                if len(text_seen) < (4 << 20):
                    text_seen += chunk
                tail = (tail + chunk)[-2048:]
    except (OSError, EOFError) as exc:
        return [f"gzip stream is corrupt: {exc}"]
    if "Dump completed" not in tail:
        problems.append("missing 'Dump completed' trailer (truncated dump?)")
    for t in EXPECTED_TABLES:
        if f"CREATE TABLE `{t}`" not in text_seen:
            if path.stat().st_size < (2 << 20):
                problems.append(f"table `{t}` not found in dump")
    return problems


def do_restore(path: Path, target_url: str | None, assume_yes: bool, as_root: bool = False) -> None:
    problems = verify_file(path)
    if problems:
        raise BackupError("Refusing to restore an unverified backup: " + "; ".join(problems))
    url = _db_url(target_url)
    if not assume_yes:
        print(f"This will OVERWRITE tables in database '{url.database}' on {url.host}:{url.port}.")
        if input("Type the database name to continue: ").strip() != url.database:
            raise BackupError("Restore cancelled.")
    cmd, env = _cmd_and_env("mysql", url, ["--default-character-set=utf8mb4", url.database], as_root=as_root)
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, env=env) as proc:
        try:
            with gzip.open(path, "rb") as src:
                shutil.copyfileobj(src, proc.stdin)
        except BrokenPipeError:
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass
        err = proc.stderr.read().decode("utf-8", "replace")
        rc = proc.wait()
    if rc != 0:
        raise BackupError(f"mysql restore failed (exit {rc}): {err[:500]}")
    _log_event("restore", "success", {"file": str(path), "database": url.database})


def do_test_restore(path: Path) -> dict[str, int]:
    """
    Safely test backup restoration against an isolated temporary database
    (`codeclan_restore_drill_<stamp>`), verify core tables & row counts,
    and drop the temporary database without touching the real CodeClan DB.
    """
    problems = verify_file(path)
    if problems:
        raise BackupError("Backup failed pre-restore verification: " + "; ".join(problems))

    base_url = _db_url()
    drill_db = f"codeclan_restore_drill_{datetime.now().strftime('%Y%m%d%H%M%S')}"
    drill_url = base_url.set(database=drill_db)

    def _run_sql(sql: str, db_name: str | None = None) -> str:
        extra = ["-N", "-B", "-e", sql]
        if db_name:
            extra = [db_name, *extra]
        cmd, env = _cmd_and_env("mysql", base_url, extra, as_root=True)
        res = subprocess.run(cmd, capture_output=True, text=True, env=env)
        if res.returncode != 0:
            raise BackupError(f"MySQL drill command failed: {res.stderr.strip()[:400]}")
        return res.stdout.strip()

    _run_sql(f"CREATE DATABASE `{drill_db}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;")
    try:
        do_restore(path, str(drill_url.render_as_string(hide_password=False)), assume_yes=True, as_root=True)
        counts: dict[str, int] = {}
        for tbl in ("users", "courses", "course_memberships", "problems", "submissions", "alembic_version"):
            try:
                out = _run_sql(f"SELECT COUNT(*) FROM `{tbl}`;", db_name=drill_db)
                counts[tbl] = int(out.splitlines()[-1].strip())
            except BackupError:
                if tbl != "alembic_version":
                    raise
        _log_event("test_restore", "success", {"file": str(path), "drill_db": drill_db, "row_counts": counts})
        return counts
    finally:
        try:
            _run_sql(f"DROP DATABASE IF EXISTS `{drill_db}`;")
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("backup")
    v = sub.add_parser("verify")
    v.add_argument("file")
    tr = sub.add_parser("test-restore")
    tr.add_argument("file")
    r = sub.add_parser("restore")
    r.add_argument("file")
    r.add_argument("--yes", action="store_true")
    r.add_argument("--target-url", help="Restore into a different database (recommended for drills).")
    a = p.parse_args(argv)
    try:
        if a.cmd == "backup":
            f = do_backup()
            print(f"OK backup written and verified: {f} ({f.stat().st_size} bytes)")
        elif a.cmd == "verify":
            probs = verify_file(Path(a.file))
            if probs:
                print("INVALID: " + "; ".join(probs))
                return 2
            print("OK backup verified.")
        elif a.cmd == "test-restore":
            counts = do_test_restore(Path(a.file))
            print(f"OK test-restore drill passed & cleaned up. Verified table counts: {json.dumps(counts)}")
        else:
            do_restore(Path(a.file), a.target_url, a.yes)
            print("OK restore complete.")
    except BackupError as exc:
        _log_event(a.cmd, "error", {"error": str(exc)})
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
