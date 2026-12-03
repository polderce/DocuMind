import asyncio
import json
import logging
import struct
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timedelta
from itertools import batched
from math import isfinite
from tempfile import SpooledTemporaryFile
from typing import BinaryIO
from uuid import UUID

from sqlalchemy import delete, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.local import EMBEDDING_DIMENSIONS
from app.ai.providers import EmbeddingProvider
from app.core.config import get_settings
from app.core.http import ApiError
from app.db.base import DatabaseFailure
from app.documents.extraction import InvalidDocument, extract_sources, split_source
from app.documents.queries import active_documents, locked_document
from app.documents.storage import get_storage
from app.documents.uploads import document_session
from app.knowledge.models import KnowledgeBaseModel
from app.models import DocumentChunkModel, DocumentModel

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
RETRY_BASE_SECONDS = 5
STEP_TIMEOUT = 125
PROCESS_LEASE = timedelta(seconds=180)
RENEW_AFTER = 30
REPUBLISH_AFTER = timedelta(seconds=30)
SAFE_FAILURE = "Document processing failed"
INVALID_CONTENT = "Document has invalid content or no extractable text"
VECTOR_FORMAT = struct.Struct(f"{EMBEDDING_DIMENSIONS}f")


@asynccontextmanager
async def _locked_active_document(
    db: AsyncSession, document_id: UUID, *, owner_id: UUID | None = None
) -> AsyncIterator[DocumentModel | None]:
    async with db.begin():
        query = select(DocumentModel.knowledge_base_id).where(
            DocumentModel.id == document_id, DocumentModel.accepted_at.is_not(None)
        )
        if owner_id is not None:
            query = query.join(KnowledgeBaseModel).where(
                KnowledgeBaseModel.owner_id == owner_id
            )
        base_id = await db.scalar(query)
        if base_id is None:
            if owner_id is not None:
                raise ApiError(404, "not_found", "Document not found")
            yield None
            return
        # Match deletion's lock order. Other workers can share the base lock.
        base = await db.scalar(
            select(KnowledgeBaseModel)
            .where(KnowledgeBaseModel.id == base_id)
            .with_for_update(read=True)
        )
        document = await locked_document(db, base_id, document_id) if base else None
        if document is None:
            if owner_id is not None:
                raise ApiError(404, "not_found", "Document not found")
        elif (
            base.deletion_started_at is not None
            or document.deletion_started_at is not None
        ):
            if owner_id is not None:
                raise ApiError(409, "deletion_in_progress", "Deletion in progress")
            document = None
        yield document


async def reprocess_document(owner_id: UUID, document_id: UUID) -> DocumentModel:
    async with document_session() as db:
        async with _locked_active_document(db, document_id, owner_id=owner_id) as doc:
            assert doc is not None
            if doc.status != "failed":
                raise ApiError(409, "document_not_failed", "Document is not failed")
            # Change the delivery counter while giving the new cycle a full retry budget.
            doc.processing_attempts += 1
            doc.processing_cycle_start = doc.processing_attempts
            doc.processing_due_at = None
            doc.error_message = None
            doc.status = "pending"
        return doc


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
    attempts = document.processing_attempts - document.processing_cycle_start
    if attempts >= MAX_ATTEMPTS:
        document.status = "failed"
        document.error_message = SAFE_FAILURE
        document.processing_due_at = None
    else:
        delay = RETRY_BASE_SECONDS * 2 ** max(0, attempts - 1)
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


async def _claim(document_id: UUID, previous_attempts: int) -> DocumentModel | None:
    async with (
        document_session() as db,
        _locked_active_document(db, document_id) as doc,
    ):
        if (
            doc is None
            or doc.status != "pending"
            or doc.processing_attempts != previous_attempts
            or doc.processing_attempts - doc.processing_cycle_start >= MAX_ATTEMPTS
        ):
            return None
        now = await db.scalar(select(func.clock_timestamp()))
        doc.status = "processing"
        doc.error_message = None
        doc.processing_attempts += 1
        doc.processing_due_at = now + PROCESS_LEASE
        return doc


@asynccontextmanager
async def _current_attempt(
    document_id: UUID, attempt: int
) -> AsyncIterator[tuple[AsyncSession, DocumentModel | None, datetime]]:
    async with (
        document_session() as db,
        _locked_active_document(db, document_id) as doc,
    ):
        now = await db.scalar(select(func.clock_timestamp()))
        if doc is not None and (
            doc.status != "processing"
            or doc.processing_attempts != attempt
            or doc.processing_due_at is None
            or doc.processing_due_at <= now
        ):
            doc = None
        yield db, doc, now


async def _finish(
    document_id: UUID,
    attempt: int,
    *,
    artifacts: BinaryIO | None = None,
    invalid: bool = False,
) -> None:
    async with _current_attempt(document_id, attempt) as (db, doc, now):
        if doc is None:
            return
        if artifacts is not None:
            chunk = DocumentChunkModel
            await db.execute(delete(chunk).where(chunk.document_id == document_id))
            artifacts.seek(0)
            for batch in batched(artifacts, 128):
                await db.execute(
                    insert(chunk).execution_options(render_nulls=True),
                    [dict(json.loads(row), document_id=document_id) for row in batch],
                )
            doc.status = "completed"
            doc.processing_due_at = None
        elif invalid:
            doc.status = "failed"
            doc.error_message = INVALID_CONTENT
            doc.processing_due_at = None
        else:
            _retry_or_fail(doc, now)


async def _renew(document_id: UUID, attempt: int) -> bool:
    async with _current_attempt(document_id, attempt) as (db, doc, now):
        if doc is None:
            return False
        await db.execute(
            update(DocumentModel)
            .where(DocumentModel.id == document_id)
            .values(
                processing_due_at=now + PROCESS_LEASE,
                updated_at=DocumentModel.updated_at,
            )
        )
        return True


async def process_document(
    document_id: UUID, previous_attempts: int, *, embedder: EmbeddingProvider
) -> None:
    document = await _claim(document_id, previous_attempts)
    if document is None:
        return
    attempt = document.processing_attempts
    loop = asyncio.get_running_loop()
    renew_at = loop.time() + RENEW_AFTER
    chunk_bytes = get_settings().EMBEDDING_CHUNK_BYTES
    with SpooledTemporaryFile(max_size=1024 * 1024) as artifacts:
        try:
            async with asyncio.timeout(STEP_TIMEOUT):
                stored = await get_storage().open(document.object_key)
                sources = await asyncio.to_thread(
                    extract_sources, stored, document.content_type, document.file_size
                )
            ordinal = 0
            for page_number, text in sources:
                for passage in split_source(text, page_number, chunk_bytes):
                    if loop.time() >= renew_at:
                        if not await _renew(document_id, attempt):
                            return
                        renew_at = loop.time() + RENEW_AFTER
                    async with asyncio.timeout(STEP_TIMEOUT):
                        embedding = await embedder.embed(passage.text)
                    vector = VECTOR_FORMAT.unpack(VECTOR_FORMAT.pack(*embedding))
                    if not any(vector) or not all(map(isfinite, vector)):
                        raise ValueError("Invalid embedding")
                    row = dict(asdict(passage), ordinal=ordinal, embedding=vector)
                    artifacts.write(
                        json.dumps(row, separators=(",", ":")).encode() + b"\n"
                    )
                    ordinal += 1
            if not ordinal:
                raise InvalidDocument
            await _finish(document_id, attempt, artifacts=artifacts)
        except InvalidDocument:
            await _finish(document_id, attempt, invalid=True)
        except Exception:  # noqa: BLE001
            # Processor failures are recoverable but details may contain document data.
            logger.warning("document_processing_attempt_failed")
            try:
                await _finish(document_id, attempt)
            except DatabaseFailure:
                logger.warning("document_processing_state_unavailable")
