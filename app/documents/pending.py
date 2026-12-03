from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.documents.queries import active_documents
from app.models import DocumentModel


async def pending_document_ids(db: AsyncSession, limit: int = 100) -> Sequence[UUID]:
    """Discover durable work from an independent consumer session."""
    document = DocumentModel
    return (
        await db.scalars(
            active_documents()
            .with_only_columns(document.id)
            .where(document.status == "pending")
            .order_by(document.accepted_at, document.id)
            .limit(limit)
        )
    ).all()
