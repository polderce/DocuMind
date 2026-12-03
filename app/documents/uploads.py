import logging
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.http import ApiError
from app.db.base import DatabaseFailure, get_db
from app.documents.intake import Upload
from app.documents.storage import ObjectStorage, StorageError
from app.knowledge.models import KnowledgeBaseModel
from app.knowledge.queries import require_owned_base
from app.models import DocumentModel
from app.models.document import get_utc_now

logger = logging.getLogger(__name__)

OBJECT_PREFIX = "documents/"
document_session = asynccontextmanager(get_db)


def upload_unavailable() -> ApiError:
    return ApiError(503, "upload_unavailable", "Upload unavailable")


async def locked_document(
    db: AsyncSession, base_id: UUID, document_id: UUID
) -> DocumentModel | None:
    return await db.scalar(
        select(DocumentModel)
        .where(
            DocumentModel.id == document_id,
            DocumentModel.knowledge_base_id == base_id,
        )
        .with_for_update()
    )


async def cleanup_upload(
    storage: ObjectStorage, base_id: UUID, document_id: UUID
) -> DocumentModel | None:
    """Resolve the current database state before any object cleanup."""
    async with document_session() as db:
        base = await db.scalar(
            select(KnowledgeBaseModel.id)
            .where(KnowledgeBaseModel.id == base_id)
            .with_for_update()
        )
        if base is None:
            return None
        document = await locked_document(db, base_id, document_id)
        if document is None or document.accepted_at is not None:
            return document

        # A failed delete leaves the persisted key available for a later retry.
        await storage.delete(document.object_key)
        await db.delete(document)
        await db.commit()
        return None


async def persist_upload(
    storage: ObjectStorage,
    owner_id: UUID,
    base_id: UUID,
    upload: Upload,
) -> DocumentModel:
    document_id = uuid4()
    try:
        async with document_session() as db:
            await require_owned_base(db, owner_id, base_id, lock=True)
            db.add(
                DocumentModel(
                    id=document_id,
                    knowledge_base_id=base_id,
                    object_key=f"{OBJECT_PREFIX}{document_id.hex}",
                    filename=upload.filename,
                    content_type=upload.content_type,
                    file_size=upload.size,
                )
            )
            await db.commit()
    except DatabaseFailure:
        # Even if the reservation committed, PUT has not been started.
        raise upload_unavailable() from None

    try:
        async with document_session() as db:
            await require_owned_base(db, owner_id, base_id, lock=True)
            document = await locked_document(db, base_id, document_id)
            if document is None:
                raise upload_unavailable()
            await storage.put(
                document.object_key, upload.file, upload.size, upload.content_type
            )
            document.accepted_at = get_utc_now()
            await db.commit()
            return document
    except DatabaseFailure, StorageError:
        # The previous connection is closed. Locking again waits for any
        # in-flight commit and distinguishes an accepted file from cleanup work.
        try:
            accepted = await cleanup_upload(storage, base_id, document_id)
        except DatabaseFailure, StorageError:
            logger.warning("upload_recovery_pending")
        else:
            if accepted is not None:
                return accepted
        raise upload_unavailable() from None
