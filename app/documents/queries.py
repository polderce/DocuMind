from datetime import datetime
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.http import ApiError
from app.knowledge.models import KnowledgeBaseModel
from app.models import DocumentModel


def accepted_documents() -> Select[tuple[DocumentModel, datetime | None]]:
    return (
        select(DocumentModel, KnowledgeBaseModel.deletion_started_at)
        .join(KnowledgeBaseModel)
        .where(DocumentModel.accepted_at.is_not(None))
    )


def active_documents() -> Select[tuple[DocumentModel, datetime | None]]:
    return accepted_documents().where(
        DocumentModel.deletion_started_at.is_(None),
        KnowledgeBaseModel.deletion_started_at.is_(None),
    )


def owned_documents(owner_id: UUID) -> Select[tuple[DocumentModel, datetime | None]]:
    return accepted_documents().where(KnowledgeBaseModel.owner_id == owner_id)


async def require_owned_document(
    db: AsyncSession, owner_id: UUID, document_id: UUID
) -> tuple[DocumentModel, datetime | None]:
    row = (
        await db.execute(
            owned_documents(owner_id)
            .where(DocumentModel.id == document_id)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if row is None:
        raise ApiError(404, "not_found", "Document not found")
    document, base_deletion_started_at = row
    return document, base_deletion_started_at


async def locked_document(
    db: AsyncSession, base_id: UUID, document_id: UUID
) -> DocumentModel | None:
    return await db.scalar(
        select(DocumentModel)
        .where(
            DocumentModel.id == document_id, DocumentModel.knowledge_base_id == base_id
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
