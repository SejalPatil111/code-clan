"""AI Mentor: mentor_conversations + mentor_messages (private, per user).

Revision ID: 0007
Revises: 0006
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mentor_conversations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
    )
    op.create_index("ix_mentor_conversations_id", "mentor_conversations", ["id"])
    op.create_index("ix_mentor_conv_user_updated", "mentor_conversations", ["user_id", "updated_at"])
    op.create_table(
        "mentor_messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("mentor_conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.String(10), nullable=False),
        sa.Column("content", sa.Text().with_variant(mysql.MEDIUMTEXT(), "mysql"), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
    )
    op.create_index("ix_mentor_messages_id", "mentor_messages", ["id"])
    op.create_index("ix_mentor_msg_conv", "mentor_messages", ["conversation_id"])
    op.create_index("ix_mentor_msg_role_time", "mentor_messages", ["role", "created_at"])


def downgrade() -> None:
    op.drop_table("mentor_messages")
    op.drop_table("mentor_conversations")
