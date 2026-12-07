"""Submission.code and Submission.files_json: TEXT -> MEDIUMTEXT (MySQL).

MySQL TEXT is limited to 65,535 bytes, but the API accepts 256 KB single-file and 512 KB
multi-file submissions, which raised "Data too long". MEDIUMTEXT (16 MB) widens the column
losslessly - existing rows are untouched. Other columns are intentionally NOT widened.

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "mysql":
        return  # SQLite TEXT is unbounded
    op.alter_column("submissions", "code", existing_type=sa.Text(), type_=mysql.MEDIUMTEXT(), existing_nullable=False)
    op.alter_column("submissions", "files_json", existing_type=sa.Text(), type_=mysql.MEDIUMTEXT(), existing_nullable=True)


def downgrade() -> None:
    if op.get_bind().dialect.name != "mysql":
        return
    # Safety: narrowing would silently truncate (or fail on) rows above 64 KB - refuse instead.
    bind = op.get_bind()
    too_big = bind.execute(sa.text(
        "SELECT COUNT(*) FROM submissions WHERE LENGTH(code) > 65535 OR LENGTH(COALESCE(files_json,'')) > 65535"
    )).scalar()
    if too_big:
        raise RuntimeError(f"Refusing downgrade: {too_big} submission(s) exceed 64 KB and would be truncated.")
    op.alter_column("submissions", "code", existing_type=mysql.MEDIUMTEXT(), type_=sa.Text(), existing_nullable=False)
    op.alter_column("submissions", "files_json", existing_type=mysql.MEDIUMTEXT(), type_=sa.Text(), existing_nullable=True)
