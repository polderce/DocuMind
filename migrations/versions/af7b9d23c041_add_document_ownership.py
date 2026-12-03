"""Add knowledge bases and enforce document ownership.

Revision ID: af7b9d23c041
Revises: ce82bd67a914
"""

import sqlalchemy as sa
from alembic import op

revision = "af7b9d23c041"
down_revision = "ce82bd67a914"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("LOCK TABLE documents IN ACCESS EXCLUSIVE MODE")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM documents) THEN
                RAISE EXCEPTION 'Cannot add ownership while ownerless documents exist.';
            END IF;
        END;
        $$;
        """
    )
    op.create_table(
        "knowledge_bases",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_knowledge_bases_owner_created_id",
        "knowledge_bases",
        ["owner_id", "created_at", "id"],
    )
    op.add_column(
        "documents", sa.Column("knowledge_base_id", sa.Uuid(), nullable=False)
    )
    op.create_foreign_key(
        "fk_documents_knowledge_base",
        "documents",
        "knowledge_bases",
        ["knowledge_base_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_documents_knowledge_base_created_id",
        "documents",
        ["knowledge_base_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.execute("LOCK TABLE knowledge_bases, documents IN ACCESS EXCLUSIVE MODE")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM knowledge_bases)
               OR EXISTS (SELECT 1 FROM documents) THEN
                RAISE EXCEPTION 'Cannot remove ownership while owned records exist.';
            END IF;
        END;
        $$;
        """
    )
    op.drop_index("ix_documents_knowledge_base_created_id", table_name="documents")
    op.drop_constraint("fk_documents_knowledge_base", "documents", type_="foreignkey")
    op.drop_column("documents", "knowledge_base_id")
    op.drop_table("knowledge_bases")
