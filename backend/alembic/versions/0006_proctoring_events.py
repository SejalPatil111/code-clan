"""Coding-test proctoring audit trail: proctoring_events.

Revision ID: 0006
Revises: 0005
"""
from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "proctoring_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("coding_test_id", sa.Integer(), sa.ForeignKey("coding_tests.id"), nullable=False),
        sa.Column("attempt_id", sa.Integer(), sa.ForeignKey("coding_test_students.id"), nullable=False),
        sa.Column("student_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("event_type", sa.String(30), nullable=False),
        sa.Column("detail", sa.String(255), nullable=True),
        sa.Column("client_time", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
    )
    op.create_index("ix_proctoring_events_id", "proctoring_events", ["id"])
    op.create_index("ix_proctoring_test_student", "proctoring_events", ["coding_test_id", "student_id"])
    op.create_index("ix_proctoring_attempt", "proctoring_events", ["attempt_id"])


def downgrade() -> None:
    op.drop_table("proctoring_events")
