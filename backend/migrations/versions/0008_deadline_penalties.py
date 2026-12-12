"""Deadline penalty system: penalty_policies, student_penalties, penalty_events + analytics indexes.

Revision ID: 0008
Revises: 0007
"""
from alembic import op
import sqlalchemy as sa

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "penalty_policies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("activity_type", sa.String(20), nullable=False),
        sa.Column("activity_id", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("grace_minutes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("penalty_percent", sa.Float(), nullable=False, server_default="5"),
        sa.Column("period_hours", sa.Float(), nullable=False, server_default="24"),
        sa.Column("max_penalty_percent", sa.Float(), nullable=False, server_default="25"),
        sa.Column("xp_penalty_per_period", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_xp_penalty", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("missed_xp_penalty", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("allow_late_submission", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("final_deadline", sa.DateTime(), nullable=True),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.UniqueConstraint("activity_type", "activity_id", name="uq_penalty_policy_activity"),
    )
    op.create_index("ix_penalty_policies_id", "penalty_policies", ["id"])

    op.create_table(
        "student_penalties",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("activity_type", sa.String(20), nullable=False),
        sa.Column("activity_id", sa.Integer(), nullable=False),
        sa.Column("student_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("policy_id", sa.Integer(), sa.ForeignKey("penalty_policies.id"), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("deadline", sa.DateTime(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(), nullable=True),
        sa.Column("effective_at", sa.DateTime(), nullable=True),
        sa.Column("late_minutes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("periods_late", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("penalty_percent", sa.Float(), nullable=False, server_default="0"),
        sa.Column("original_marks", sa.Float(), nullable=True),
        sa.Column("penalty_marks", sa.Float(), nullable=False, server_default="0"),
        sa.Column("final_marks", sa.Float(), nullable=True),
        sa.Column("max_marks", sa.Float(), nullable=True),
        sa.Column("xp_deduction", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("excused", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("excused_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("excused_at", sa.DateTime(), nullable=True),
        sa.Column("excuse_reason", sa.String(255), nullable=True),
        sa.Column("first_applied_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.UniqueConstraint("activity_type", "activity_id", "student_id", name="uq_student_penalty_activity_student"),
    )
    op.create_index("ix_student_penalties_id", "student_penalties", ["id"])
    op.create_index("ix_student_penalty_student", "student_penalties", ["student_id"])
    op.create_index("ix_student_penalty_activity", "student_penalties", ["activity_type", "activity_id"])

    op.create_table(
        "penalty_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("student_penalty_id", sa.Integer(), sa.ForeignKey("student_penalties.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_type", sa.String(20), nullable=False),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
    )
    op.create_index("ix_penalty_events_id", "penalty_events", ["id"])
    op.create_index("ix_penalty_event_penalty", "penalty_events", ["student_penalty_id"])

    # Performance indexes for analytics queries across hundreds/thousands of students
    op.create_index("ix_submissions_user_submitted", "submissions", ["user_id", "submitted_at"])
    op.create_index("ix_submissions_submitted_at", "submissions", ["submitted_at"])


def downgrade() -> None:
    op.drop_index("ix_submissions_submitted_at", table_name="submissions")
    op.drop_index("ix_submissions_user_submitted", table_name="submissions")
    op.drop_table("penalty_events")
    op.drop_table("student_penalties")
    op.drop_table("penalty_policies")
