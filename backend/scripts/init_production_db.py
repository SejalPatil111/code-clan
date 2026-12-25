"""
CodeClan Clean Production Database Initialization Tool (Phase 8).

Safely initializes a brand-new (or explicitly confirmed) production database with:
  1. Complete Alembic schema migration (`upgrade head`) — zero demo users or sample activities.
  2. Foreign-key-aware table classification & dry-run inspection (default mode).
  3. Explicit confirmation guards (`--execute`, `--confirm-database <name>`, and
     `--confirm-phrase "INITIALIZE CLEAN PRODUCTION DATABASE"`) so an active database
     can NEVER be accidentally wiped by a normal restart or stray command.
  4. Optional one-time first-administrator bootstrap (recorded in `audit_logs`).

Usage (inside backend container or backend/ directory):
    # Safe inspection (dry-run, default — makes NO changes):
    python -m scripts.init_production_db --dry-run

    # Verify a brand-new empty production DB and run migrations:
    python -m scripts.init_production_db --verify-clean

    # Explicitly clean a staging/pre-production DB and initialize clean schema:
    python -m scripts.init_production_db --execute \
        --confirm-database codeclan_prod \
        --confirm-phrase "INITIALIZE CLEAN PRODUCTION DATABASE"
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from typing import Dict, List, Tuple

from sqlalchemy import inspect, text

from app.audit import audit
from app.database import SessionLocal, engine
from app.db_migrate import upgrade_database
from app.user_admin import UserAdminError, bootstrap_first_admin

REQUIRED_CONFIRMATION_PHRASE = "INITIALIZE CLEAN PRODUCTION DATABASE"

# System & migration metadata tables that MUST ALWAYS be preserved.
PRESERVED_SYSTEM_TABLES = (
    "alembic_version",
)

# Governance / audit / deletion job metadata tables (preserved by default; cleared only
# when `--clear-audit-history` is explicitly passed on a pre-launch staging/dev clone).
GOVERNANCE_TABLES = (
    "clan_deletion_jobs",
    "audit_logs",
)

# Application data tables in strict foreign-key leaf-to-root deletion order.
# No blind TRUNCATE or FOREIGN_KEY_CHECKS=0 is ever used.
FK_ORDERED_DATA_TABLES: Tuple[Tuple[str, str], ...] = (
    # Level 1: Leaf records (results, telemetry, messages, snapshots)
    ("submission_results", "submission_evaluation"),
    ("proctoring_events", "exam_proctoring"),
    ("penalty_events", "deadline_penalties"),
    ("mentor_messages", "ai_mentor"),
    ("leaderboard_season_results", "xp_seasons"),
    # Level 2: Student-activity links, conversations, seasons, memberships
    ("academic_practical_students", "academic_practicals"),
    ("assignment_students", "assignments"),
    ("coding_test_students", "coding_tests"),
    ("student_penalties", "deadline_penalties"),
    ("mentor_conversations", "ai_mentor"),
    ("leaderboard_seasons", "xp_seasons"),
    ("course_activities", "courses_and_clans"),
    ("course_memberships", "courses_and_clans"),
    # Level 3: Submissions, activity-problem links, policies, problem assets
    ("submissions", "submissions"),
    ("assignment_problems", "assignments"),
    ("coding_test_problems", "coding_tests"),
    ("penalty_policies", "deadline_penalties"),
    ("test_cases", "coding_problems"),
    ("problem_datasets", "coding_problems"),
    # Level 4: Top-level academic activities & courses/clans
    ("academic_practicals", "academic_practicals"),
    ("assignments", "assignments"),
    ("coding_tests", "coding_tests"),
    ("problems", "coding_problems"),
    ("courses", "courses_and_clans"),
    # Level 5: User accounts (root entity)
    ("users", "users"),
)


def _current_database_name() -> str:
    if engine.dialect.name == "sqlite":
        return engine.url.database or "sqlite"
    with engine.connect() as conn:
        row = conn.execute(text("SELECT DATABASE()")).scalar()
        return str(row or "")


def inspect_database_state() -> Dict[str, object]:
    """Inspect all tables, row counts, and classification without mutating data."""
    insp = inspect(engine)
    existing = set(insp.get_table_names())
    db_name = _current_database_name()
    counts: Dict[str, int] = {}
    with engine.connect() as conn:
        for tbl in sorted(existing):
            counts[tbl] = int(conn.execute(text(f"SELECT COUNT(*) FROM `{tbl}`")).scalar() or 0)

    data_rows_total = sum(counts.get(t, 0) for t, _ in FK_ORDERED_DATA_TABLES if t in existing)
    gov_rows_total = sum(counts.get(t, 0) for t in GOVERNANCE_TABLES if t in existing)
    known = set(PRESERVED_SYSTEM_TABLES) | set(GOVERNANCE_TABLES) | {t for t, _ in FK_ORDERED_DATA_TABLES}
    unknown = sorted(existing - known)

    return {
        "database": db_name,
        "dialect": engine.dialect.name,
        "existing_tables": sorted(existing),
        "table_counts": counts,
        "data_rows_total": data_rows_total,
        "governance_rows_total": gov_rows_total,
        "unknown_tables": unknown,
        "is_clean_production_ready": data_rows_total == 0 and "alembic_version" in existing,
    }


def _print_report(state: Dict[str, object], clear_audit: bool) -> None:
    print("=" * 72)
    print(f"CodeClan Production Initialization Report — Database: {state['database']} ({state['dialect']})")
    print("=" * 72)
    counts: Dict[str, int] = state["table_counts"]  # type: ignore[assignment]

    print("\n[1] PRESERVED SYSTEM / MIGRATION TABLES (never cleared):")
    for t in PRESERVED_SYSTEM_TABLES:
        print(f"  - {t:32} rows={counts.get(t, 0)}")

    print(f"\n[2] GOVERNANCE / AUDIT TABLES ({'WILL CLEAR (--clear-audit-history)' if clear_audit else 'PRESERVED'}):")
    for t in GOVERNANCE_TABLES:
        print(f"  - {t:32} rows={counts.get(t, 0)}")

    print("\n[3] APPLICATION DATA TABLES (FK leaf-to-root deletion order):")
    for t, category in FK_ORDERED_DATA_TABLES:
        if t in counts:
            print(f"  - {t:32} [{category:22}] rows={counts[t]}")

    if state["unknown_tables"]:
        print(f"\n[!] WARNING: Unclassified tables found (will NOT be touched): {state['unknown_tables']}")

    print("\nSummary:")
    print(f"  Total application data rows : {state['data_rows_total']}")
    print(f"  Total governance/audit rows : {state['governance_rows_total']}")
    print(f"  Clean production ready?     : {'YES' if state['is_clean_production_ready'] else 'NO'}")
    print("=" * 72)


def clean_production_database(
    *,
    confirm_database: str,
    confirm_phrase: str,
    clear_audit_history: bool = False,
) -> Dict[str, int]:
    """
    Atomically delete all temporary/development application records in strict FK order,
    preserving `alembic_version` (and `audit_logs`/`clan_deletion_jobs` unless explicitly cleared).
    Records `production_database_initialized` in `audit_logs`.
    """
    actual_db = _current_database_name()
    if confirm_database.strip() != actual_db:
        raise RuntimeError(
            f"Database confirmation mismatch: expected '{actual_db}', got '{confirm_database.strip()}'. Aborting."
        )
    if confirm_phrase.strip() != REQUIRED_CONFIRMATION_PHRASE:
        raise RuntimeError(
            f"Confirmation phrase mismatch. Required exact phrase: '{REQUIRED_CONFIRMATION_PHRASE}'. Aborting."
        )

    upgrade_database()
    existing = set(inspect(engine).get_table_names())
    deleted_counts: Dict[str, int] = {}

    with engine.begin() as conn:
        for tbl, _cat in FK_ORDERED_DATA_TABLES:
            if tbl in existing:
                res = conn.execute(text(f"DELETE FROM `{tbl}`"))
                deleted_counts[tbl] = int(res.rowcount or 0)
        if clear_audit_history:
            for tbl in GOVERNANCE_TABLES:
                if tbl in existing:
                    res = conn.execute(text(f"DELETE FROM `{tbl}`"))
                    deleted_counts[tbl] = int(res.rowcount or 0)

    db = SessionLocal()
    try:
        audit(
            "production_database_initialized",
            actor_id=None,
            actor_role="operator",
            db=db,
            database=actual_db,
            deleted_rows_total=sum(deleted_counts.values()),
            clear_audit_history=clear_audit_history,
        )
        db.commit()
    finally:
        db.close()

    return deleted_counts


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="init_production_db",
        description="CodeClan Clean Production Database Initialization & Verification Tool",
    )
    parser.add_argument("--dry-run", action="store_true", help="Inspect tables and row counts without modifying data (default).")
    parser.add_argument("--verify-clean", action="store_true", help="Run Alembic migrations and exit 0 only if database has zero temporary data.")
    parser.add_argument("--execute", action="store_true", help="Execute FK-ordered cleanup on the target database (requires confirmations).")
    parser.add_argument("--confirm-database", default="", help="Exact database name to confirm destructive cleanup.")
    parser.add_argument("--confirm-phrase", default="", help=f'Must equal "{REQUIRED_CONFIRMATION_PHRASE}".')
    parser.add_argument("--clear-audit-history", action="store_true", help="Also clear audit_logs and clan_deletion_jobs before recording init event.")
    parser.add_argument("--create-admin-email", default=None, help="Optionally bootstrap the first administrator immediately after initialization.")
    parser.add_argument("--create-admin-name", default="Department Administrator")
    parser.add_argument("--bootstrap-token", default=None, help="One-time bootstrap token (if FIRST_ADMIN_BOOTSTRAP_TOKEN is set).")
    parser.add_argument("--json", action="store_true", help="Output summary as JSON.")

    args = parser.parse_args(argv)

    if args.verify_clean:
        upgrade_database()
        state = inspect_database_state()
        if args.json:
            print(json.dumps(state, indent=2, default=str))
        else:
            _print_report(state, clear_audit=False)
        return 0 if state["is_clean_production_ready"] else 2

    if not args.execute:
        state = inspect_database_state()
        if args.json:
            print(json.dumps(state, indent=2, default=str))
        else:
            _print_report(state, clear_audit=args.clear_audit_history)
            print("\nDry-run only: NO records were modified.")
            print("To execute cleanup on a target database, pass:")
            print(
                f'  --execute --confirm-database {state["database"]} '
                f'--confirm-phrase "{REQUIRED_CONFIRMATION_PHRASE}"'
            )
        return 0

    try:
        deleted = clean_production_database(
            confirm_database=args.confirm_database,
            confirm_phrase=args.confirm_phrase,
            clear_audit_history=args.clear_audit_history,
        )
        print(f"Clean production database initialized. Total rows removed: {sum(deleted.values())}")
        if args.create_admin_email:
            pw = os.getenv("CODECLAN_ADMIN_PASSWORD") or getpass.getpass("First admin password (min 12 chars): ")
            expected_tok = os.getenv("FIRST_ADMIN_BOOTSTRAP_TOKEN", "").strip() or None
            db = SessionLocal()
            try:
                admin = bootstrap_first_admin(
                    db,
                    args.create_admin_name,
                    args.create_admin_email,
                    pw,
                    expected_token=expected_tok,
                    provided_token=args.bootstrap_token,
                )
                print(f"First administrator created: {admin.email} (id={admin.id}). Bootstrap is now disabled.")
            finally:
                db.close()
        return 0
    except (RuntimeError, UserAdminError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
