"""Add private file metadata and durable upload acceptance.

Revision ID: 8e04c88a37f1
Revises: af7b9d23c041
"""

import sqlalchemy as sa
from alembic import op

revision = "8e04c88a37f1"
down_revision = "af7b9d23c041"
branch_labels = None
depends_on = None


def require_empty_documents() -> None:
    op.execute("LOCK TABLE documents IN ACCESS EXCLUSIVE MODE")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM documents) THEN
                RAISE EXCEPTION 'Cannot change upload schema while documents exist.';
            END IF;
        END;
        $$;
        """
    )


def upgrade() -> None:
    require_empty_documents()
    op.alter_column("documents", "filename", type_=sa.String(255))
    op.alter_column("documents", "storage_path", new_column_name="object_key")
    op.add_column("documents", sa.Column("accepted_at", sa.DateTime(timezone=True)))
    op.create_unique_constraint("uq_documents_object_key", "documents", ["object_key"])
    op.create_check_constraint(
        "ck_documents_content_type",
        "documents",
        "content_type IN ('application/pdf', 'text/plain')",
    )
    op.create_check_constraint("ck_documents_file_size", "documents", "file_size > 0")
    op.create_check_constraint(
        "ck_documents_status",
        "documents",
        "status IN ('pending', 'processing', 'completed', 'failed')",
    )


def downgrade() -> None:
    require_empty_documents()
    for constraint in (
        "ck_documents_status",
        "ck_documents_file_size",
        "ck_documents_content_type",
    ):
        op.drop_constraint(constraint, "documents", type_="check")
    op.drop_constraint("uq_documents_object_key", "documents", type_="unique")
    op.drop_column("documents", "accepted_at")
    op.alter_column("documents", "object_key", new_column_name="storage_path")
    op.alter_column("documents", "filename", type_=sa.String(50))
