"""
Legacy column catch-up for databases created BEFORE Alembic was introduced.

Used exactly once per legacy database: `app.db_migrate.upgrade_database()` runs this to make sure
an un-versioned database really has every baseline column, then stamps Alembic revision 0001.
New schema changes must be Alembic migrations - do not add anything here.
"""
from sqlalchemy import inspect, text


def run_legacy_column_catchup(engine):
    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())

    if "users" in table_names:
        user_cols = {c["name"] for c in inspector.get_columns("users")}
        if "password_hash" not in user_cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE users ADD COLUMN password_hash VARCHAR(255) NULL"))
        if "invite_token_hash" not in user_cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE users ADD COLUMN invite_token_hash VARCHAR(128) NULL"))
        if "invite_expires_at" not in user_cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE users ADD COLUMN invite_expires_at DATETIME NULL"))
        if "token_version" not in user_cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE users ADD COLUMN token_version INT NOT NULL DEFAULT 0"))

    if "problems" in table_names:
        prob_cols = {c["name"] for c in inspector.get_columns("problems")}
        prob_alters = []
        if "environment_id" not in prob_cols:
            prob_alters.append("ADD COLUMN environment_id VARCHAR(40) NOT NULL DEFAULT 'cp'")
        if "problem_type" not in prob_cols:
            prob_alters.append("ADD COLUMN problem_type VARCHAR(40) NOT NULL DEFAULT 'competitive'")
        if "evaluation_type" not in prob_cols:
            prob_alters.append("ADD COLUMN evaluation_type VARCHAR(40) NOT NULL DEFAULT 'exact'")
        if "evaluation_config" not in prob_cols:
            prob_alters.append("ADD COLUMN evaluation_config TEXT NULL")
        if "resource_overrides" not in prob_cols:
            prob_alters.append("ADD COLUMN resource_overrides TEXT NULL")
        if "starter_files" not in prob_cols:
            prob_alters.append("ADD COLUMN starter_files TEXT NULL")
        if "entry_point" not in prob_cols:
            prob_alters.append("ADD COLUMN entry_point VARCHAR(120) NULL")
        if "max_score" not in prob_cols:
            prob_alters.append("ADD COLUMN max_score FLOAT NOT NULL DEFAULT 10.0")
        if prob_alters:
            with engine.begin() as conn:
                for stmt in prob_alters:
                    conn.execute(text(f"ALTER TABLE problems {stmt}"))

    if "submissions" in table_names:
        sub_cols = {c["name"] for c in inspector.get_columns("submissions")}
        alter_stmts = []
        if "passed_count" not in sub_cols:
            alter_stmts.append("ADD COLUMN passed_count INT NOT NULL DEFAULT 0")
        if "total_count" not in sub_cols:
            alter_stmts.append("ADD COLUMN total_count INT NOT NULL DEFAULT 0")
        if "error_message" not in sub_cols:
            alter_stmts.append("ADD COLUMN error_message TEXT NULL")
        if "started_at" not in sub_cols:
            alter_stmts.append("ADD COLUMN started_at DATETIME NULL")
        if "evaluated_at" not in sub_cols:
            alter_stmts.append("ADD COLUMN evaluated_at DATETIME NULL")
        if "attempt_count" not in sub_cols:
            alter_stmts.append("ADD COLUMN attempt_count INT NOT NULL DEFAULT 0")
        if "files_json" not in sub_cols:
            alter_stmts.append("ADD COLUMN files_json TEXT NULL")
        if "entry_point" not in sub_cols:
            alter_stmts.append("ADD COLUMN entry_point VARCHAR(120) NULL")
        if "metrics_json" not in sub_cols:
            alter_stmts.append("ADD COLUMN metrics_json TEXT NULL")
        if "practical_id" not in sub_cols:
            alter_stmts.append("ADD COLUMN practical_id INT NULL")
        if alter_stmts:
            with engine.begin() as conn:
                for stmt in alter_stmts:
                    conn.execute(text(f"ALTER TABLE submissions {stmt}"))

    if "coding_test_students" in table_names:
        cts_cols = {c["name"] for c in inspector.get_columns("coding_test_students")}
        cts_alters = []
        if "xp_awarded" not in cts_cols:
            cts_alters.append("ADD COLUMN xp_awarded TINYINT(1) NOT NULL DEFAULT 0")
        if "xp_awarded_amount" not in cts_cols:
            cts_alters.append("ADD COLUMN xp_awarded_amount INT NOT NULL DEFAULT 0")
        if "xp_awarded_at" not in cts_cols:
            cts_alters.append("ADD COLUMN xp_awarded_at DATETIME NULL")
        if cts_alters:
            with engine.begin() as conn:
                for stmt in cts_alters:
                    conn.execute(text(f"ALTER TABLE coding_test_students {stmt}"))
                # Backfill existing completed test records so historical XP rewards are preserved
                conn.execute(
                    text(
                        "UPDATE coding_test_students "
                        "SET xp_awarded = 1, xp_awarded_amount = 10, xp_awarded_at = COALESCE(submitted_at, NOW()) "
                        "WHERE status IN ('submitted', 'completed') AND xp_awarded = 0"
                    )
                )

    if "assignments" in table_names:
        asgn_cols = {c["name"] for c in inspector.get_columns("assignments")}
        if "allow_copy_paste" not in asgn_cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE assignments ADD COLUMN allow_copy_paste TINYINT(1) NOT NULL DEFAULT 1"))

    if "coding_tests" in table_names:
        ct_cols = {c["name"] for c in inspector.get_columns("coding_tests")}
        if "allow_copy_paste" not in ct_cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE coding_tests ADD COLUMN allow_copy_paste TINYINT(1) NOT NULL DEFAULT 0"))
