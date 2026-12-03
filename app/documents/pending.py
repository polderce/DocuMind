from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DocumentModel


async def pending_document_ids(db: AsyncSession, limit: int = 100) -> Sequence[UUID]:
    """Discover durable work from an independent consumer session."""
    document = DocumentModel
    return (
        await db.scalars(
            select(document.id)
            .where(document.accepted_at.is_not(None), document.status == "pending")
            .order_by(document.accepted_at, document.id)
            .limit(limit)
        )
    ).all()
