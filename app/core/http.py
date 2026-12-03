from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException

from app.db.base import get_db

DatabaseSession = Annotated[AsyncSession, Depends(get_db, scope="function")]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: UUID


class ErrorResponse(BaseModel):
    error: ErrorDetail


class ApiError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers or {}


def error_response(request: Request, error: ApiError) -> JSONResponse:
    return JSONResponse(
        status_code=error.status_code,
        content={
            "error": {
                "code": error.code,
                "message": error.message,
                "request_id": request.state.request_id,
            }
        },
        headers={"Cache-Control": "no-store", **error.headers},
    )


async def handle_api_error(request: Request, error: ApiError) -> JSONResponse:
    return error_response(request, error)


class ApiRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handle = super().get_route_handler()

        async def route_handler(request: Request) -> Response:
            try:
                response = await handle(request)
            except RequestValidationError:
                return error_response(
                    request, ApiError(422, "validation_error", "Invalid request")
                )
            except HTTPException as error:
                if error.status_code != 400:
                    raise
                return error_response(
                    request, ApiError(422, "validation_error", "Invalid request")
                )
            response.headers.setdefault("Cache-Control", "no-store")
            return response

        return route_handler


RESOURCE_ERRORS = {code: {"model": ErrorResponse} for code in (401, 404, 422, 500, 503)}
