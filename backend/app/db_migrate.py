"""
Database schema management (Phase 8).

* MySQL (and any non-SQLite DB): Alembic is the single source of truth.
    - Brand-new / empty database  -> `alembic upgrade head` builds everything.
    - Legacy database (tables exist, no `alembic_version`, created by the old create_all +
      ALTER TABLE startup code) -> missing legacy columns are caught up ONCE, the baseline
      revision is *stamped* (never re-run against the existing data), then `upgrade head`.
    - Already versioned database -> `alembic upgrade head`.
* SQLite (offline test suite only): `Base.metadata.create_all` for speed.

Set AUTO_MIGRATE=false to skip migrations at startup (run `python scripts/db_upgrade.py` by hand).
Take a backup first: `python scripts/db_backup.py backup`.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from app.database import Base, engine

logger = logging.getLogger("codeclan.migrate")

BASELINE_REVISION = "0001"
_ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def _config() -> Config:
    cfg = Config(str(_ALEMBIC_INI))
    cfg.set_main_option("script_location", str(_ALEMBIC_INI.parent / "migrations"))
    return cfg


def is_legacy_unversioned_db() -> bool:
    tables = set(inspect(engine).get_table_names())
    return "alembic_version" not in tables and "users" in tables


def upgrade_database() -> None:
    if engine.dialect.name == "sqlite":
        import app.models  # noqa: F401
        Base.metadata.create_all(bind=engine)
        return
    if os.getenv("AUTO_MIGRATE", "true").lower() != "true":
        logger.info("AUTO_MIGRATE=false: skipping schema migrations at startup.")
        return
    # Backend and grader start together: serialise migrations with a MySQL advisory lock.
    from sqlalchemy import text
    with engine.connect() as lock_conn:
        locked = False
        if engine.dialect.name == "mysql":
            locked = bool(lock_conn.execute(text("SELECT GET_LOCK('codeclan_migrate', 120)")).scalar())
        try:
            _run_migrations()
        finally:
            if locked:
                lock_conn.execute(text("SELECT RELEASE_LOCK('codeclan_migrate')"))


def _run_migrations() -> None:
    cfg = _config()
    if is_legacy_unversioned_db():
        from app.legacy_schema import run_legacy_column_catchup
        logger.warning("Legacy (pre-Alembic) database detected: catching up columns and stamping baseline.")
        # Create any baseline table that is missing (baseline upgrade() skips existing ones),
        # then bring existing tables' columns up to the baseline shape, then stamp.
        command.upgrade(cfg, BASELINE_REVISION)
        run_legacy_column_catchup(engine)
    command.upgrade(cfg, "head")
