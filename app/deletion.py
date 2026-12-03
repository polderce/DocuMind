import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.http import ApiError
from app.db.base import DatabaseFailure, get_db
from app.documents.queries import locked_document, require_owned_document
from app.documents.storage import StorageError, get_storage
from app.knowledge.models import KnowledgeBaseModel, utc_now
from app.knowledge.queries import owned_bases, require_active_base, require_owned_base
from app.models import DocumentModel

logger = logging.getLogger(__name__)
_session = asynccontextmanager(get_db)


@asynccontextmanager
async def deletion_session(request_id: str) -> AsyncIterator[AsyncSession]:
    try:
        async with _session() as db:
            yield db
    except DatabaseFailure, StorageError:
        logger.warning("deletion_incomplete request_id=%s", request_id)
        raise ApiError(503, "deletion_incomplete", "Deletion incomplete") from None


async def delete_document(owner_id: UUID, document_id: UUID, request_id: str) -> None:
    async with deletion_session(request_id) as db:
        document, base_marker = await require_owned_document(db, owner_id, document_id)
        if base_marker is not None:
            raise ApiError(409, "deletion_in_progress", "Deletion in progress")
        base_id = document.knowledge_base_id
        require_active_base(await require_owned_base(db, owner_id, base_id, lock=True))
        document = await locked_document(db, base_id, document_id)
        if document is None:
            raise ApiError(404, "not_found", "Document not found")
        if document.deletion_started_at is None:
            document.deletion_started_at = utc_now()
        await db.commit()

        base = await db.scalar(
            owned_bases(owner_id)
            .where(KnowledgeBaseModel.id == base_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if base is None:
            return  # A concurrent base deletion completed after marking.
        require_active_base(base)
        document = await locked_document(db, base_id, document_id)
        if document is not None:
            await get_storage().delete(document.object_key)
            await db.delete(document)
            await db.commit()


async def delete_knowledge_base(
    owner_id: UUID, base_id: UUID, *, confirmed: bool, request_id: str
) -> None:
    async with deletion_session(request_id) as db:
        base = await require_owned_base(db, owner_id, base_id, lock=True)
        documents = select(DocumentModel).where(
            DocumentModel.knowledge_base_id == base_id
        )
        # Include upload reservations so their object keys are also cleaned up.
        if (
            not confirmed
            and await db.scalar(documents.with_only_columns(DocumentModel.id).limit(1))
            is not None
        ):
            raise ApiError(
                409, "confirmation_required", "Confirm knowledge base deletion"
            )
        if base.deletion_started_at is None:
            base.deletion_started_at = utc_now()
        await db.commit()

        base = await db.scalar(
            owned_bases(owner_id)
            .where(KnowledgeBaseModel.id == base_id)
            .with_for_update()
        )
        if base is None:
            return  # A concurrent request completed this deletion.
        rows = (
            await db.scalars(documents.order_by(DocumentModel.id).with_for_update())
        ).all()
        if rows:
            storage = get_storage()
            for document in rows:
                await storage.delete(document.object_key)
                await db.delete(document)
        # The RESTRICT foreign key requires document rows to be removed first.
        await db.flush()
        await db.delete(base)
        await db.commit()
