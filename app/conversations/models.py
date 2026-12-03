from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.document import get_utc_now


class ConversationModel(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint(
            "(scope_type = 'collection' AND target_id IS NULL) OR "
            "(scope_type IN ('document', 'knowledge_base') AND target_id IS NOT NULL)",
            name="ck_conversations_scope",
        ),
        Index("ix_conversations_owner_created_id", "owner_id", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    scope_type: Mapped[str] = mapped_column(String(14))
    # Keep the original target UUID when the live document or base is deleted.
    target_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=get_utc_now
    )


class MessageModel(Base):
    __tablename__ = "conversation_messages"
    __table_args__ = (
        UniqueConstraint(
            "conversation_id", "position", name="uq_conversation_messages_position"
        ),
        CheckConstraint(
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

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(BigInteger)
    role: Mapped[str] = mapped_column(String(9))
    status: Mapped[str | None] = mapped_column(String(21))
    text: Mapped[str | None] = mapped_column(Text)
    citations: Mapped[list[dict[str, object]]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=get_utc_now
    )
