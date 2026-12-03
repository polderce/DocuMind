import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.documents.queries import active_documents, locked_document
from app.documents.uploads import document_session
from app.knowledge.models import KnowledgeBaseModel
from app.models import DocumentModel

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
RETRY_BASE_SECONDS = 5
PROCESS_TIMEOUT = 30
PROCESS_LEASE = timedelta(seconds=60)
REPUBLISH_AFTER = timedelta(seconds=30)
SAFE_FAILURE = "Document processing failed"


@asynccontextmanager
async def _locked_active_document(
    db: AsyncSession, document_id: UUID
) -> AsyncIterator[DocumentModel | None]:
    async with db.begin():
        base_id = await db.scalar(
            select(DocumentModel.knowledge_base_id).where(
                DocumentModel.id == document_id
            )
        )
        if base_id is None:
            yield None
            return
        # Match deletion's lock order. Other workers can share the base lock.
        active_base = await db.scalar(
            select(KnowledgeBaseModel.id)
            .where(
                KnowledgeBaseModel.id == base_id,
                KnowledgeBaseModel.deletion_started_at.is_(None),
            )
            .with_for_update(read=True)
        )
        if active_base is None:
            yield None
            return
        document = await locked_document(db, base_id, document_id)
        if (
            document is None
            or document.accepted_at is None
            or document.deletion_started_at is not None
        ):
            yield None
            return
        yield document


async def due_document_ids(limit: int) -> list[UUID]:
    document = DocumentModel
    async with document_session() as db:
        return list(
            await db.scalars(
                active_documents()
                .with_only_columns(document.id)
                .where(
                    document.status.in_(("pending", "processing")),
                    or_(
                        document.processing_due_at.is_(None),
                        document.processing_due_at <= func.now(),
                    ),
                )
                .order_by(
                    func.coalesce(document.processing_due_at, document.accepted_at),
                    document.id,
                )
                .limit(limit)
            )
        )


def _retry_or_fail(document: DocumentModel, now: datetime) -> None:
    if document.processing_attempts >= MAX_ATTEMPTS:
        document.status = "failed"
        document.error_message = SAFE_FAILURE
        document.processing_due_at = None
    else:
        delay = RETRY_BASE_SECONDS * 2 ** max(0, document.processing_attempts - 1)
        document.status = "pending"
        document.error_message = None
        document.processing_due_at = now + timedelta(seconds=delay)


async def reserve_dispatch(document_id: UUID) -> int | None:
    async with (
        document_session() as db,
        _locked_active_document(db, document_id) as doc,
    ):
        if doc is None or doc.status not in {"pending", "processing"}:
            return None
        now = await db.scalar(select(func.clock_timestamp()))
        if doc.processing_due_at is not None and doc.processing_due_at > now:
            return None
        if doc.status == "processing":
            _retry_or_fail(doc, now)
            return None
        # Keep the public updated_at unchanged when only rescheduling publication.
        await db.execute(
            update(DocumentModel)
            .where(DocumentModel.id == document_id)
            .values(
                processing_due_at=now + REPUBLISH_AFTER,
                updated_at=DocumentModel.updated_at,
            )
        )
        return doc.processing_attempts


async def _claim(document_id: UUID, previous_attempts: int) -> int | None:
    async with (
        document_session() as db,
        _locked_active_document(db, document_id) as doc,
    ):
        if (
            doc is None
            or doc.status != "pending"
            or doc.processing_attempts != previous_attempts
            or doc.processing_attempts >= MAX_ATTEMPTS
        ):
            return None
        now = await db.scalar(select(func.clock_timestamp()))
        doc.status = "processing"
        doc.error_message = None
        doc.processing_attempts += 1
        doc.processing_due_at = now + PROCESS_LEASE
        return doc.processing_attempts


async def _finish(document_id: UUID, attempt: int, *, failed: bool) -> None:
    async with (
        document_session() as db,
        _locked_active_document(db, document_id) as doc,
    ):
        if (
            doc is None
            or doc.status != "processing"
            or doc.processing_attempts != attempt
        ):
            return
        now = await db.scalar(select(func.clock_timestamp()))
        if doc.processing_due_at is None or doc.processing_due_at <= now:
            return
        if failed:
            _retry_or_fail(doc, now)
        else:
            doc.status = "completed"
            doc.processing_due_at = None


async def process_stub(document_id: UUID) -> None:
    """Complete the current processing step without creating artifacts."""


async def process_document(document_id: UUID, previous_attempts: int) -> None:
    attempt = await _claim(document_id, previous_attempts)
    if attempt is None:
        return
    failed = False
    try:
        async with asyncio.timeout(PROCESS_TIMEOUT):
            await process_stub(document_id)
    except Exception:  # noqa: BLE001
        # Processor failures are recoverable but details may contain document data.
        logger.warning("document_processing_attempt_failed")
        failed = True
    await _finish(document_id, attempt, failed=failed)
