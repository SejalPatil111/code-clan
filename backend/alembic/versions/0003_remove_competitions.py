"""Remove the abandoned Competitions feature.

Drops `competition_participants`, `competition_problems`, `competitions` and the nullable
`submissions.competition_id` FK/column. Nothing else is touched (submissions, leaderboard,
coding tests keep working).

SAFETY: the upgrade REFUSES to run if any competition row exists, or any submission still
references a competition, so no academic data can be lost silently. Back up first
(`python scripts/db_backup.py backup`) and, only if you really want to discard that data, set
ALLOW_DROP_COMPETITION_DATA=true. Downgrade recreates the empty structures (data is not restored).

Revision ID: 0003
Revises: 0002
"""
import os

from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

_COMP_TABLES = ("competition_participants", "competition_problems", "competitions")


def _count(bind, sql):
    return bind.execute(sa.text(sql)).scalar() or 0


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())
    sub_cols = {c["name"] for c in insp.get_columns("submissions")}

    if os.getenv("ALLOW_DROP_COMPETITION_DATA", "false").lower() != "true":
        rows = sum(_count(bind, f"SELECT COUNT(*) FROM {t}") for t in _COMP_TABLES if t in tables)
        linked = _count(bind, "SELECT COUNT(*) FROM submissions WHERE competition_id IS NOT NULL") if "competition_id" in sub_cols else 0
        if rows or linked:
            raise RuntimeError(
                f"Refusing to drop competition tables: {rows} competition row(s) and {linked} linked "
                "submission(s) exist. Back up, then set ALLOW_DROP_COMPETITION_DATA=true to proceed."
            )

    if "competition_id" in sub_cols:
        if bind.dialect.name == "mysql":
            for fk in insp.get_foreign_keys("submissions"):
                if fk.get("constrained_columns") == ["competition_id"] and fk.get("name"):
                    op.drop_constraint(fk["name"], "submissions", type_="foreignkey")
            op.drop_column("submissions", "competition_id")
        else:
            with op.batch_alter_table("submissions") as batch:
                batch.drop_column("competition_id")

    for t in _COMP_TABLES:  # children first
        if t in tables:
            op.drop_table(t)


def downgrade() -> None:
    op.create_table(
        "competitions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("start_time", sa.DateTime(), nullable=True),
        sa.Column("end_time", sa.DateTime(), nullable=True),
        sa.Column("type", sa.String(50), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP")),
    )
    op.create_index("ix_competitions_id", "competitions", ["id"])
    op.create_table(
        "competition_problems",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("competition_id", sa.Integer(), sa.ForeignKey("competitions.id"), nullable=False),
        sa.Column("problem_id", sa.Integer(), sa.ForeignKey("problems.id"), nullable=False),
        sa.Column("marks", sa.Float(), nullable=False),
    )
    op.create_index("ix_competition_problems_id", "competition_problems", ["id"])
    op.create_table(
        "competition_participants",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("competition_id", sa.Integer(), sa.ForeignKey("competitions.id"), nullable=False),
        sa.Column("student_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("registered_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("rank", sa.Integer(), nullable=True),
    )
    op.create_index("ix_competition_participants_id", "competition_participants", ["id"])
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("submissions") as batch:
            batch.add_column(sa.Column("competition_id", sa.Integer(), nullable=True))
            batch.create_foreign_key("fk_submissions_competition_id", "competitions", ["competition_id"], ["id"])
    else:
        op.add_column("submissions", sa.Column("competition_id", sa.Integer(), nullable=True))
        op.create_foreign_key("fk_submissions_competition_id", "submissions", "competitions", ["competition_id"], ["id"])
