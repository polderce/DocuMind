"""Store conversations with fixed scopes and completed turns.

Revision ID: 3b6c1a9e72d4
Revises: 91dc42b7a316
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "3b6c1a9e72d4"
down_revision = "91dc42b7a316"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("scope_type", sa.String(14), nullable=False),
        sa.Column("target_id", sa.Uuid()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(scope_type = 'collection' AND target_id IS NULL) OR "
            "(scope_type IN ('document', 'knowledge_base') AND target_id IS NOT NULL)",
            name="ck_conversations_scope",
        ),
    )
    op.create_index(
        "ix_conversations_owner_created_id",
        "conversations",
        ["owner_id", "created_at", "id"],
    )
    op.create_table(
        "conversation_messages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "conversation_id",
            sa.Uuid(),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.BigInteger(), nullable=False),
        sa.Column("role", sa.String(9), nullable=False),
        sa.Column("status", sa.String(21)),
        sa.Column("text", sa.Text()),
        sa.Column("citations", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "conversation_id", "position", name="uq_conversation_messages_position"
        ),
        sa.CheckConstraint(
            "position > 0 AND jsonb_typeof(citations) = 'array' AND CASE "
            "WHEN role = 'user' THEN position % 2 = 1 AND status IS NULL "
            "AND text IS NOT NULL AND citations = '[]'::jsonb "
            "WHEN role = 'assistant' AND status = 'answered' THEN position % 2 = 0 "
            "AND text IS NOT NULL AND citations <> '[]'::jsonb "
            "WHEN role = 'assistant' AND status = 'insufficient_evidence' "
            "THEN position % 2 = 0 AND text IS NULL AND citations = '[]'::jsonb "
            "ELSE FALSE END",
            name="ck_conversation_messages_content",
        ),
    )


def downgrade() -> None:
    op.execute(
        "LOCK TABLE conversations, conversation_messages IN ACCESS EXCLUSIVE MODE"
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM conversations) THEN
                RAISE EXCEPTION 'Cannot remove conversations while history exists.';
            END IF;
        END;
        $$;
        """
    )
    op.drop_table("conversation_messages")
    op.drop_table("conversations")
