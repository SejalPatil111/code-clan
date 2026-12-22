"""Batch-specific roll numbers on course_memberships + explicit coding test assignment support.

Revision ID: 0010
Revises: 0009
"""
from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    dialect = bind.dialect.name

    # 1. course_memberships.roll_number + index + unique constraint (course_id, roll_number)
    cm_cols = {c["name"] for c in inspector.get_columns("course_memberships")}
    if "roll_number" not in cm_cols:
        if dialect == "sqlite":
            with op.batch_alter_table("course_memberships") as batch_op:
                batch_op.add_column(sa.Column("roll_number", sa.String(40), nullable=True))
                batch_op.create_unique_constraint(
                    "uq_course_membership_course_roll",
                    ["course_id", "roll_number"],
                )
                batch_op.create_index(
                    "ix_course_mem_course_roll",
                    ["course_id", "roll_number"],
                )
        else:
            op.add_column("course_memberships", sa.Column("roll_number", sa.String(40), nullable=True))
            op.create_unique_constraint(
                "uq_course_membership_course_roll",
                "course_memberships",
                ["course_id", "roll_number"],
            )
            op.create_index(
                "ix_course_mem_course_roll",
                "course_memberships",
                ["course_id", "roll_number"],
            )

    # 2. coding_tests.is_restricted_assignment (default False for full backward compatibility)
    ct_cols = {c["name"] for c in inspector.get_columns("coding_tests")}
    if "is_restricted_assignment" not in ct_cols:
        op.add_column(
            "coding_tests",
            sa.Column(
                "is_restricted_assignment",
                sa.Boolean(),
                nullable=False,
                server_default="0",
            ),
        )

    # 3. coding_test_students.assigned_at (tracks explicit assignment timestamp)
    cts_cols = {c["name"] for c in inspector.get_columns("coding_test_students")}
    if "assigned_at" not in cts_cols:
        op.add_column(
            "coding_test_students",
            sa.Column("assigned_at", sa.DateTime(), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    op.drop_column("coding_test_students", "assigned_at")
    op.drop_column("coding_tests", "is_restricted_assignment")

    if dialect == "sqlite":
        with op.batch_alter_table("course_memberships") as batch_op:
            batch_op.drop_index("ix_course_mem_course_roll")
            batch_op.drop_constraint("uq_course_membership_course_roll", type_="unique")
            batch_op.drop_column("roll_number")
    else:
        op.drop_index("ix_course_mem_course_roll", table_name="course_memberships")
        op.drop_constraint("uq_course_membership_course_roll", "course_memberships", type_="unique")
        op.drop_column("course_memberships", "roll_number")
