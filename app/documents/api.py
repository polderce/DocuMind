from collections.abc import Sequence
from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import Select, select

from app.auth.api import CurrentUser
from app.core.http import (
    RESOURCE_ERRORS,
    ApiError,
    ApiRoute,
    DatabaseSession,
    Limit,
    Offset,
)
from app.knowledge.models import KnowledgeBaseModel
from app.knowledge.queries import owned_bases, require_owned_base
from app.models import DocumentModel
from app.schemas.document import DocumentResponse

router = APIRouter(
    prefix="/documents",
    tags=["documents"],
    route_class=ApiRoute,
    responses=RESOURCE_ERRORS,
)


def owned_documents(owner_id: UUID) -> Select[tuple[DocumentModel]]:
    base_ids = owned_bases(owner_id).with_only_columns(KnowledgeBaseModel.id)
    return select(DocumentModel).where(DocumentModel.knowledge_base_id.in_(base_ids))


@router.get("/", response_model=list[DocumentResponse])
async def list_documents(
    user: CurrentUser,
    db: DatabaseSession,
    knowledge_base_id: UUID | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Sequence[DocumentModel]:
    query = owned_documents(user.id)
    if knowledge_base_id is not None:
        await require_owned_base(db, user.id, knowledge_base_id)
        query = query.where(DocumentModel.knowledge_base_id == knowledge_base_id)
    return (
        await db.scalars(
            query.order_by(DocumentModel.created_at.desc(), DocumentModel.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()


@router.get("/{document_id}", response_model=DocumentResponse)
async def read_document(
    document_id: UUID, user: CurrentUser, db: DatabaseSession
) -> DocumentModel:
    document = await db.scalar(
        owned_documents(user.id).where(DocumentModel.id == document_id)
    )
    if document is None:
        raise ApiError(404, "not_found", "Document not found")
    return document
