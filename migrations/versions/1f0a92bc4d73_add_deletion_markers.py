"""Persist deletion markers for documents and knowledge bases.

Revision ID: 1f0a92bc4d73
Revises: 8e04c88a37f1
"""

import sqlalchemy as sa
from alembic import op

revision = "1f0a92bc4d73"
down_revision = "8e04c88a37f1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("knowledge_bases", "documents"):
        op.add_column(
            table, sa.Column("deletion_started_at", sa.DateTime(timezone=True))
        )


def downgrade() -> None:
    op.execute("LOCK TABLE knowledge_bases, documents IN ACCESS EXCLUSIVE MODE")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM knowledge_bases WHERE deletion_started_at IS NOT NULL)
                OR EXISTS (SELECT 1 FROM documents WHERE deletion_started_at IS NOT NULL)
            THEN
                RAISE EXCEPTION 'Cannot remove deletion markers while deletions are incomplete.';
            END IF;
        END;
        $$;
        """
    )
    op.drop_column("documents", "deletion_started_at")
    op.drop_column("knowledge_bases", "deletion_started_at")
