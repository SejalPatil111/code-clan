"""Add nullable archived_at column to test_cases for safe edit/removal without losing submission history.

Revision ID: 0013
Revises: 0012
"""
from alembic import op
import sqlalchemy as sa

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "test_cases" not in set(inspector.get_table_names()):
        return
    cols = {c["name"] for c in inspector.get_columns("test_cases")}
    if "archived_at" not in cols:
        op.add_column("test_cases", sa.Column("archived_at", sa.DateTime(), nullable=True))
    indexes = {ix["name"] for ix in inspector.get_indexes("test_cases")}
    if "ix_test_cases_archived_at" not in indexes:
        op.create_index("ix_test_cases_archived_at", "test_cases", ["archived_at"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "test_cases" not in set(inspector.get_table_names()):
        return
    indexes = {ix["name"] for ix in inspector.get_indexes("test_cases")}
    if "ix_test_cases_archived_at" in indexes:
        op.drop_index("ix_test_cases_archived_at", table_name="test_cases")
    cols = {c["name"] for c in inspector.get_columns("test_cases")}
    if "archived_at" in cols:
        with op.batch_alter_table("test_cases") as batch_op:
            batch_op.drop_column("archived_at")
