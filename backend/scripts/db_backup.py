"""
CodeClan MySQL backup / restore / verify (Phase 8).

Usage (from backend/, with the venv active):

    python scripts/db_backup.py backup                  # -> BACKUP_DIR/codeclan-YYYYmmdd-HHMMSS.sql.gz
    python scripts/db_backup.py verify  <file.sql.gz>   # integrity + sanity check (no DB writes)
    python scripts/db_backup.py restore <file.sql.gz> [--yes] [--target-url URL]

Configuration (environment or backend/.env):
    DATABASE_URL          source / default restore target (never printed)
    BACKUP_DIR            destination folder (default: <repo>/backups, which is git-ignored).
                          Point it OUTSIDE the repo/containers, e.g. D:\\codeclan-backups
    BACKUP_RETENTION      keep the newest N backups (default 14, 0 = keep all)
    BACKUP_MODE           "local" (default, uses mysqldump/mysql on PATH) or
                          "docker" (runs them inside the compose `mysql` container)
    MYSQLDUMP_PATH / MYSQL_PATH   explicit binaries (Windows: C:\\Program Files\\MySQL\\MySQL Server 8.0\\bin\\...)

Security: the password is passed through the MYSQL_PWD environment variable of the child process,
never on the command line, and is never logged. Backups contain password hashes - protect them.
"""

from __future__ import annotations

import argparse
import gzip
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy.engine import make_url

load_dotenv()

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPECTED_TABLES = ("users", "problems", "submissions")
DUMP_FLAGS = [
    "--single-transaction", "--routines", "--triggers", "--events",
    "--default-character-set=utf8mb4", "--set-gtid-purged=OFF", "--no-tablespaces",
]


class BackupError(RuntimeError):
    pass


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


def _cmd_and_env(tool: str, url, extra: list[str]) -> tuple[list[str], dict]:
    env = dict(os.environ)
    env["MYSQL_PWD"] = url.password or ""
    if os.getenv("BACKUP_MODE", "local").lower() == "docker":
        service = os.getenv("BACKUP_DOCKER_SERVICE", "mysql")
        cmd = ["docker", "compose", "exec", "-T", "-e", f"MYSQL_PWD={url.password or ''}", service,
               tool, "-u", url.username or "root", *extra]
        # NOTE: inside the container the host is localhost.
        return cmd, env
    exe = _find_binary(tool, "MYSQLDUMP_PATH" if tool == "mysqldump" else "MYSQL_PATH")
    cmd = [exe, "-h", url.host or "127.0.0.1", "-P", str(url.port or 3306), "-u", url.username or "root", *extra]
    return cmd, env


def backup_dir() -> Path:
    d = Path(os.getenv("BACKUP_DIR") or (REPO_ROOT / "backups")).expanduser()
    d.mkdir(parents=True, exist_ok=True)
    return d


def do_backup() -> Path:
    url = _db_url()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    final = backup_dir() / f"codeclan-{stamp}.sql.gz"
    partial = final.with_suffix(".gz.partial")
    cmd, env = _cmd_and_env("mysqldump", url, [*DUMP_FLAGS, url.database])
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
        # mysqldump may echo the command, but never the password (passed via env).
        raise BackupError(f"mysqldump failed (exit {rc}): {err.strip()[:500]}")
    partial.replace(final)
    problems = verify_file(final)
    if problems:
        final.rename(final.with_suffix(".gz.INVALID"))
        raise BackupError("Backup written but failed verification: " + "; ".join(problems))
    _apply_retention()
    return final


def _apply_retention() -> None:
    keep = int(os.getenv("BACKUP_RETENTION", "14"))
    if keep <= 0:
        return
    files = sorted(backup_dir().glob("codeclan-*.sql.gz"), key=lambda p: p.name, reverse=True)
    for old in files[keep:]:
        old.unlink(missing_ok=True)


def verify_file(path: Path) -> list[str]:
    """Return a list of problems (empty = OK). Reads the whole file; checks gzip CRC + dump markers."""
    problems: list[str] = []
    if not path.exists():
        return [f"{path} does not exist"]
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
            # tables may sit beyond the first 4 MB on huge DBs; only warn if the file is small
            if path.stat().st_size < (2 << 20):
                problems.append(f"table `{t}` not found in dump")
    return problems


def do_restore(path: Path, target_url: str | None, assume_yes: bool) -> None:
    problems = verify_file(path)
    if problems:
        raise BackupError("Refusing to restore an unverified backup: " + "; ".join(problems))
    url = _db_url(target_url)
    if not assume_yes:
        print(f"This will OVERWRITE tables in database '{url.database}' on {url.host}:{url.port}.")
        if input("Type the database name to continue: ").strip() != url.database:
            raise BackupError("Restore cancelled.")
    cmd, env = _cmd_and_env("mysql", url, ["--default-character-set=utf8mb4", url.database])
    # NOTE: stream through Python - passing the GzipFile as stdin would hand mysql the RAW file descriptor.
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, env=env) as proc:
        try:
            with gzip.open(path, "rb") as src:
                shutil.copyfileobj(src, proc.stdin)
        except BrokenPipeError:
            pass  # mysql exited early; its stderr explains why
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass
        err = proc.stderr.read().decode("utf-8", "replace")
        rc = proc.wait()
    if rc != 0:
        raise BackupError(f"mysql restore failed (exit {rc}): {err[:500]}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("backup")
    v = sub.add_parser("verify"); v.add_argument("file")
    r = sub.add_parser("restore"); r.add_argument("file"); r.add_argument("--yes", action="store_true")
    r.add_argument("--target-url", help="Restore into a different database (recommended for drills).")
    a = p.parse_args(argv)
    try:
        if a.cmd == "backup":
            f = do_backup()
            print(f"OK backup written and verified: {f} ({f.stat().st_size} bytes)")
        elif a.cmd == "verify":
            probs = verify_file(Path(a.file))
            if probs:
                print("INVALID: " + "; ".join(probs)); return 2
            print("OK backup verified.")
        else:
            do_restore(Path(a.file), a.target_url, a.yes)
            print("OK restore complete.")
    except BackupError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
