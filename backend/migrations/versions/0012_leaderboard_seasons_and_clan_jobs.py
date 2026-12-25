"""Leaderboard 15-day XP seasons, historical season results, and clan deletion jobs.

Revision ID: 0012
Revises: 0011
"""
from alembic import op
import sqlalchemy as sa

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = set(inspector.get_table_names())

    if "leaderboard_seasons" not in existing:
        op.create_table(
            "leaderboard_seasons",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("course_id", sa.Integer(), sa.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False),
            sa.Column("season_number", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("start_at", sa.DateTime(), nullable=False),
            sa.Column("end_at", sa.DateTime(), nullable=False),
            sa.Column("status", sa.String(20), nullable=False, server_default="active"),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.Column("completed_at", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("course_id", "season_number", name="uq_leaderboard_season_course_num"),
        )
        op.create_index("ix_leaderboard_seasons_course_id", "leaderboard_seasons", ["course_id"])
        op.create_index("ix_leaderboard_seasons_status", "leaderboard_seasons", ["status"])
        op.create_index("ix_leaderboard_season_course_status", "leaderboard_seasons", ["course_id", "status"])

    if "leaderboard_season_results" not in existing:
        op.create_table(
            "leaderboard_season_results",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("season_id", sa.Integer(), sa.ForeignKey("leaderboard_seasons.id", ondelete="CASCADE"), nullable=False),
            sa.Column("course_id", sa.Integer(), sa.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False),
            sa.Column("student_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("student_name", sa.String(100), nullable=False),
            sa.Column("roll_number", sa.String(40), nullable=True),
            sa.Column("rank", sa.Integer(), nullable=False),
            sa.Column("seasonal_xp", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("lifetime_xp", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("problems_solved", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("tests_completed", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("xp_deducted", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("recorded_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.UniqueConstraint("season_id", "student_id", name="uq_season_result_season_student"),
        )
        op.create_index("ix_season_result_course_rank", "leaderboard_season_results", ["course_id", "season_id", "rank"])

    if "clan_deletion_jobs" not in existing:
        op.create_table(
            "clan_deletion_jobs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("course_id", sa.Integer(), nullable=False),
            sa.Column("clan_name", sa.String(200), nullable=False),
            sa.Column("actor_id", sa.Integer(), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
            sa.Column("current_stage", sa.String(80), nullable=False, server_default="initializing"),
            sa.Column("completed_stages_json", sa.Text(), nullable=True),
            sa.Column("backup_id", sa.String(200), nullable=False),
            sa.Column("report_export_ref", sa.String(200), nullable=True),
            sa.Column("summary_json", sa.Text(), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.Column("completed_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_clan_deletion_jobs_course_id", "clan_deletion_jobs", ["course_id"])
        op.create_index("ix_clan_deletion_jobs_status", "clan_deletion_jobs", ["status"])


def downgrade() -> None:
    op.drop_table("clan_deletion_jobs")
    op.drop_table("leaderboard_season_results")
    op.drop_table("leaderboard_seasons")
