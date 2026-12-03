"""Persist document processing attempts and scheduling deadlines.

Revision ID: 5c8ae2c8ce14
Revises: 1f0a92bc4d73
"""

import sqlalchemy as sa
from alembic import op

revision = "5c8ae2c8ce14"
down_revision = "1f0a92bc4d73"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column(
            "processing_attempts", sa.Integer(), server_default="0", nullable=False
        ),
    )
    op.add_column(
        "documents", sa.Column("processing_due_at", sa.DateTime(timezone=True))
    )


def downgrade() -> None:
    op.execute("LOCK TABLE documents IN ACCESS EXCLUSIVE MODE")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM documents
                WHERE status = 'processing'
                   OR (status = 'pending' AND processing_attempts > 0)
            ) THEN
                RAISE EXCEPTION 'Cannot remove scheduling while attempts are unfinished.';
            END IF;
        END;
        $$
        """
    )
    op.drop_column("documents", "processing_due_at")
    op.drop_column("documents", "processing_attempts")
