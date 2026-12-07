"""Soft delete for teacher-managed activities: archived_at on problems, assignments, coding_tests,
academic_practicals. Archiving hides an item without touching student submissions/records.

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

TABLES = ("problems", "assignments", "coding_tests", "academic_practicals")


def upgrade() -> None:
    for t in TABLES:
        with op.batch_alter_table(t) as batch:
            batch.add_column(sa.Column("archived_at", sa.DateTime(), nullable=True))
            batch.create_index(f"ix_{t}_archived_at", ["archived_at"])


def downgrade() -> None:
    for t in TABLES:
        with op.batch_alter_table(t) as batch:
            batch.drop_index(f"ix_{t}_archived_at")
            batch.drop_column("archived_at")
