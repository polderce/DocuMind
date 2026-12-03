"""Store source-linked chunks and embeddings.

Revision ID: 91dc42b7a316
Revises: 5c8ae2c8ce14
"""

import sqlalchemy as sa
from alembic import op

from app.db.vector import Vector

revision = "91dc42b7a316"
down_revision = "5c8ae2c8ce14"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column(
            "processing_cycle_start", sa.Integer(), server_default="0", nullable=False
        ),
    )
    op.create_table(
        "document_chunks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer()),
        sa.Column("start_offset", sa.Integer(), nullable=False),
        sa.Column("end_offset", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(1024), nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name="fk_document_chunks_document",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "document_id", "ordinal", name="uq_document_chunks_ordinal"
        ),
        sa.CheckConstraint(
            "ordinal >= 0 AND (page_number IS NULL OR page_number > 0) "
            "AND start_offset >= 0 AND end_offset = start_offset + char_length(text) "
            "AND end_offset > start_offset",
            name="ck_document_chunks_provenance",
        ),
    )
    # Earlier completed rows came from the stub and have no search artifacts.
    op.execute(
        """
        UPDATE documents AS doc
        SET status = 'pending', processing_due_at = NULL, error_message = NULL,
            processing_cycle_start = processing_attempts,
            updated_at = clock_timestamp()
        FROM knowledge_bases AS base
        WHERE doc.knowledge_base_id = base.id
          AND doc.status = 'completed' AND doc.accepted_at IS NOT NULL
          AND doc.deletion_started_at IS NULL AND base.deletion_started_at IS NULL
        """
    )


def downgrade() -> None:
    op.execute("LOCK TABLE documents, document_chunks IN ACCESS EXCLUSIVE MODE")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM document_chunks) THEN
                RAISE EXCEPTION 'Cannot remove document processing while chunks exist.';
            END IF;
            IF EXISTS (
                SELECT 1 FROM documents
                WHERE status IN ('pending', 'processing') AND processing_cycle_start > 0
            ) THEN
                RAISE EXCEPTION 'Cannot remove document processing during a retry cycle.';
            END IF;
        END;
        $$
        """
    )
    op.drop_table("document_chunks")
    op.drop_column("documents", "processing_cycle_start")
