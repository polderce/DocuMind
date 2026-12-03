import logging
from collections.abc import Sequence
from uuid import UUID

from fastapi import APIRouter, Request, Response
from sqlalchemy import Select, select

from app.auth.api import CurrentUser
from app.core.config import get_settings
from app.core.http import (
    RESOURCE_ERRORS,
    ApiError,
    ApiRoute,
    DatabaseSession,
    ErrorResponse,
    Limit,
    Offset,
)
from app.documents.download import DocumentDownload, close_body
from app.documents.intake import read_upload
from app.documents.storage import StorageError, get_storage
from app.documents.uploads import persist_upload, upload_unavailable
from app.knowledge.models import KnowledgeBaseModel
from app.knowledge.queries import owned_bases, require_owned_base
from app.models import DocumentModel
from app.schemas.document import DocumentResponse

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/documents",
    tags=["documents"],
    route_class=ApiRoute,
    responses=RESOURCE_ERRORS,
)
upload_router = APIRouter(
    prefix="/knowledge-bases",
    tags=["documents"],
    route_class=ApiRoute,
    responses=RESOURCE_ERRORS,
)


def owned_documents(owner_id: UUID) -> Select[tuple[DocumentModel]]:
    base_ids = owned_bases(owner_id).with_only_columns(KnowledgeBaseModel.id)
    return select(DocumentModel).where(
        DocumentModel.knowledge_base_id.in_(base_ids),
        DocumentModel.accepted_at.is_not(None),
    )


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


@upload_router.post(
    "/{knowledge_base_id}/documents",
    status_code=202,
    response_model=DocumentResponse,
    responses={
        202: {"headers": {"Location": {"schema": {"type": "string"}}}},
        413: {"model": ErrorResponse},
        415: {"model": ErrorResponse},
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file"],
                        "properties": {"file": {"type": "string", "format": "binary"}},
                    }
                }
            },
        }
    },
)
async def upload_document(
    knowledge_base_id: UUID,
    request: Request,
    response: Response,
    user: CurrentUser,
    db: DatabaseSession,
) -> DocumentResponse:
    owner_id = user.id
    await require_owned_base(db, owner_id, knowledge_base_id)
    await db.rollback()

    try:
        async with read_upload(request, get_settings().MAX_UPLOAD_BYTES) as upload:
            document = await persist_upload(
                get_storage(), owner_id, knowledge_base_id, upload
            )
    except StorageError, OSError:
        logger.warning(
            "upload_storage_unavailable request_id=%s", request.state.request_id
        )
        raise upload_unavailable() from None
    except ApiError as error:
        if error.code == "upload_unavailable":
            logger.warning("upload_unavailable request_id=%s", request.state.request_id)
        raise
    response.headers["Location"] = f"/documents/{document.id}"
    return DocumentResponse.model_validate(document).model_copy(
        update={"status": "pending"}
    )


@router.get(
    "/{document_id}/content",
    status_code=200,
    response_class=DocumentDownload,
    responses={
        200: {
            "content": {
                mime: {"schema": {"type": "string", "format": "binary"}}
                for mime in ("application/pdf", "text/plain")
            }
        }
    },
)
async def download_document(
    document_id: UUID, request: Request, user: CurrentUser, db: DatabaseSession
) -> Response:
    document = await read_document(document_id, user, db)
    request_id = request.state.request_id
    try:
        stored = await get_storage().open(document.object_key)
        if stored.size != document.file_size:
            await close_body(stored.body, request_id)
            raise StorageError("Unexpected object length")
    except StorageError:
        logger.warning("download_unavailable request_id=%s", request_id)
        raise ApiError(503, "file_unavailable", "File unavailable") from None
    return DocumentDownload(document, stored.body, request_id)
