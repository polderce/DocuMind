import logging
from collections.abc import Awaitable, Callable
from uuid import uuid4

from fastapi import FastAPI, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.auth.api import handle_auth_unavailable
from app.auth.api import router as auth_router
from app.auth.security import AuthUnavailable
from app.conversations.api import router as conversations_router
from app.core.http import (
    ApiError,
    ApiRoute,
    DatabaseSession,
    error_response,
    handle_api_error,
)
from app.db.base import DatabaseFailure
from app.documents.api import router as documents_router
from app.documents.api import upload_router
from app.knowledge.api import router as knowledge_router
from app.retrieval.api import router as retrieval_router

app = FastAPI()
app.include_router(auth_router)
app.include_router(knowledge_router)
app.include_router(documents_router)
app.include_router(upload_router)
app.include_router(retrieval_router)
app.include_router(conversations_router)
app.add_exception_handler(ApiError, handle_api_error)
app.add_exception_handler(AuthUnavailable, handle_auth_unavailable)
logger = logging.getLogger(__name__)


@app.middleware("http")
async def correlate_request(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    request.state.request_id = str(uuid4())
    try:
        response = await call_next(request)
    except Exception:
        route = request.scope.get("route")
        if not isinstance(route, ApiRoute):
            raise
        logger.error(
            "api_failure request_id=%s method=%s route=%s",
            request.state.request_id,
            request.method,
            route.path,
        )
        response = error_response(
            request, ApiError(500, "internal_error", "Internal server error")
        )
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
    if isinstance(route, ApiRoute):
        code = "database_unavailable" if error.unavailable else "internal_error"
        return error_response(request, ApiError(status_code, code, detail))
    return JSONResponse(status_code=status_code, content={"detail": detail})


@app.get("/")
async def root(db: DatabaseSession):
    await db.execute(text("SELECT 1"))
    return {
        "status": "success",
        "message": "Hello World",
        "database": "Connected successfully!",
    }
