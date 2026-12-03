from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, ForeignKey, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.ai.local import EMBEDDING_DIMENSIONS
from app.db.base import Base
from app.db.vector import Vector


class DocumentChunkModel(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "ordinal", name="uq_document_chunks_ordinal"),
        CheckConstraint(
            "ordinal >= 0 AND (page_number IS NULL OR page_number > 0) "
            "AND start_offset >= 0 AND end_offset = start_offset + char_length(text) "
            "AND end_offset > start_offset",
            name="ck_document_chunks_provenance",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "documents.id", name="fk_document_chunks_document", ondelete="CASCADE"
        )
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    page_number: Mapped[int | None] = mapped_column(Integer)
    start_offset: Mapped[int] = mapped_column(Integer)
    end_offset: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
