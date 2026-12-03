"""Create users and refresh tokens.

Revision ID: ce82bd67a914
Revises: 4224be1b83b1
"""

import sqlalchemy as sa
from alembic import op

revision = "ce82bd67a914"
down_revision = "4224be1b83b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add identity and credential tables without touching documents."""
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("email", sa.String(254), nullable=False, unique=True),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "refresh_tokens",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("family_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("id", "user_id", name="uq_refresh_tokens_id_user_id"),
        sa.ForeignKeyConstraint(
            ["family_id", "user_id"],
            ["refresh_tokens.id", "refresh_tokens.user_id"],
            name="fk_refresh_tokens_family_user",
        ),
        sa.CheckConstraint(
            "octet_length(token_hash) = 32", name="ck_refresh_tokens_hash_length"
        ),
    )
    op.create_index("ix_refresh_tokens_family_id", "refresh_tokens", ["family_id"])
    op.create_index(
        "uq_refresh_tokens_family_active",
        "refresh_tokens",
        ["family_id"],
        unique=True,
        postgresql_where=sa.text("used_at IS NULL AND revoked_at IS NULL"),
    )


def downgrade() -> None:
    """Remove only empty authentication tables."""
    connection = op.get_bind()
    connection.execute(
        sa.text("LOCK TABLE users, refresh_tokens IN ACCESS EXCLUSIVE MODE")
    )
    if connection.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM users)")):
        raise RuntimeError("Cannot downgrade while authentication data exists.")
    op.drop_table("refresh_tokens")
    op.drop_table("users")
