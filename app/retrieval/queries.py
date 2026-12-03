from datetime import datetime
from uuid import UUID

from sqlalchemy import Float, Select, bindparam
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.http import ApiError
from app.documents.queries import active_documents, require_owned_document
from app.knowledge.models import KnowledgeBaseModel
from app.knowledge.queries import require_active_base, require_owned_base
from app.models import DocumentChunkModel, DocumentModel
from app.retrieval.schemas import (
    DocumentScope,
    KnowledgeBaseScope,
    SearchHit,
    SearchScope,
)


async def require_active_scope(
    db: AsyncSession, owner_id: UUID, scope: SearchScope
) -> None:
    if isinstance(scope, DocumentScope):
        document, base_deletion = await require_owned_document(
            db, owner_id, scope.document_id
        )
        if document.deletion_started_at is not None or base_deletion is not None:
            raise ApiError(409, "deletion_in_progress", "Deletion in progress")
    elif isinstance(scope, KnowledgeBaseScope):
        require_active_base(
            await require_owned_base(db, owner_id, scope.knowledge_base_id)
        )


def _eligible_chunks(
    owner_id: UUID, scope: SearchScope
) -> Select[tuple[DocumentModel, datetime | None]]:
    query = (
        active_documents()
        .select_from(DocumentModel)
        .join_from(DocumentModel, DocumentChunkModel)
        .where(
            KnowledgeBaseModel.owner_id == owner_id, DocumentModel.status == "completed"
        )
    )
    if isinstance(scope, DocumentScope):
        query = query.where(DocumentModel.id == scope.document_id)
    elif isinstance(scope, KnowledgeBaseScope):
        query = query.where(DocumentModel.knowledge_base_id == scope.knowledge_base_id)
    return query


async def nearest_chunks(
    db: AsyncSession,
    owner_id: UUID,
    scope: SearchScope,
    embedding: list[float],
    limit: int,
) -> list[SearchHit]:
    chunk = DocumentChunkModel
    vector = bindparam("query_embedding", embedding, type_=chunk.embedding.type)
    distance = chunk.embedding.op("<=>", return_type=Float)(vector).label(
        "cosine_distance"
    )
    query = _eligible_chunks(owner_id, scope).with_only_columns(
        chunk.id.label("chunk_id"),
        chunk.document_id,
        DocumentModel.knowledge_base_id,
        DocumentModel.filename,
        chunk.text,
        chunk.ordinal,
        chunk.page_number,
        chunk.start_offset,
        chunk.end_offset,
        distance,
    )
    rows = await db.execute(query.order_by(distance, chunk.id).limit(limit))
    return [SearchHit.model_validate(row) for row in rows.mappings()]


async def eligible_chunk_ids(
    db: AsyncSession, owner_id: UUID, scope: SearchScope, chunk_ids: set[UUID]
) -> set[UUID]:
    chunk = DocumentChunkModel
    query = (
        _eligible_chunks(owner_id, scope)
        .with_only_columns(chunk.id)
        .where(chunk.id.in_(chunk_ids))
    )
    return set(await db.scalars(query))
