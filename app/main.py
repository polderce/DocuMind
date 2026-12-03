import logging
from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.api import (
    AuthError,
    AuthRoute,
    auth_error_response,
    handle_auth_error,
    handle_auth_unavailable,
)
from app.auth.api import router as auth_router
from app.auth.security import AuthUnavailable
from app.db.base import DatabaseFailure, get_db
from app.models import DocumentModel
from app.schemas.document import DocumentCreate, DocumentResponse

app = FastAPI()
app.include_router(auth_router)
app.add_exception_handler(AuthError, handle_auth_error)
app.add_exception_handler(AuthUnavailable, handle_auth_unavailable)
logger = logging.getLogger(__name__)
DatabaseSession = Annotated[AsyncSession, Depends(get_db, scope="function")]


@app.middleware("http")
async def correlate_request(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    request.state.request_id = str(uuid4())
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    return response


@app.exception_handler(DatabaseFailure)
async def handle_database_failure(
    request: Request, error: DatabaseFailure
) -> JSONResponse:
    if error.unavailable:
        status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        detail = "Database unavailable"
    else:
        status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
        detail = "Internal server error"

    route = request.scope.get("route")
    logger.error(
        "database_failure request_id=%s method=%s route=%s status=%d",
        request.state.request_id,
        request.method,
        getattr(route, "path", "<unknown>"),
        status_code,
    )
    if isinstance(route, AuthRoute):
        code = "database_unavailable" if error.unavailable else "internal_error"
        return auth_error_response(request, AuthError(status_code, code, detail))
    return JSONResponse(status_code=status_code, content={"detail": detail})


@app.get("/")
async def root(db: DatabaseSession):
    await db.execute(text("SELECT 1"))
    return {
        "status": "success",
        "message": "Hello World",
        "database": "Connected successfully!",
    }


@app.post(
    "/documents/", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED
)
async def create_document(document: DocumentCreate, db: DatabaseSession):
    item = DocumentModel(**document.model_dump())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@app.get("/documents/{document_id}", response_model=DocumentResponse)
async def read_document(document_id: UUID, db: DatabaseSession):
    document = await db.get(DocumentModel, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return document


@app.get("/documents/", response_model=list[DocumentResponse])
async def list_documents(db: DatabaseSession):
    query = select(DocumentModel)
    result = await db.execute(query)
    documents = result.scalars().all()

    return documents
