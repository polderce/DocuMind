import logging
from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import InvalidTokenError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException

from app.auth import service
from app.auth.models import UserModel
from app.auth.schemas import (
    Credentials,
    ErrorResponse,
    RefreshRequest,
    Registration,
    TokenPair,
    User,
)
from app.auth.security import AuthUnavailable, access_subject, get_signing_key
from app.db.base import DatabaseFailure, get_db

logger = logging.getLogger(__name__)
AuthSession = Annotated[AsyncSession, Depends(get_db, scope="function")]
_bearer = HTTPBearer(auto_error=False)
_BEARER_CHALLENGE = {"WWW-Authenticate": "Bearer"}


class AuthError(Exception):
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


def auth_error_response(request: Request, error: AuthError) -> JSONResponse:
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


async def handle_auth_error(request: Request, error: AuthError) -> JSONResponse:
    return auth_error_response(request, error)


async def handle_auth_unavailable(
    request: Request, error: AuthUnavailable
) -> JSONResponse:
    logger.error("auth_unavailable request_id=%s", request.state.request_id)
    return auth_error_response(
        request, AuthError(503, "auth_unavailable", "Authentication unavailable")
    )


class AuthRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handle = super().get_route_handler()

        async def route_handler(request: Request) -> Response:
            try:
                response = await handle(request)
            except RequestValidationError:
                return auth_error_response(
                    request, AuthError(422, "validation_error", "Invalid request")
                )
            except HTTPException as error:
                if error.status_code != 400:
                    raise
                return auth_error_response(
                    request, AuthError(422, "validation_error", "Invalid request")
                )
            except AuthError, AuthUnavailable, DatabaseFailure:
                raise
            except Exception:  # noqa: BLE001 - Keep credential failures out of tracebacks.
                logger.error("auth_failure request_id=%s", request.state.request_id)
                return auth_error_response(
                    request, AuthError(500, "internal_error", "Internal server error")
                )
            response.headers["Cache-Control"] = "no-store"
            return response

        return route_handler


router = APIRouter(
    prefix="/auth",
    tags=["auth"],
    route_class=AuthRoute,
    responses={
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)


def unauthorized() -> AuthError:
    return AuthError(
        401, "invalid_access_token", "Authentication required", _BEARER_CHALLENGE
    )


async def get_actor_id(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> UUID:
    if credentials is None:
        raise unauthorized()
    try:
        return access_subject(credentials.credentials, get_signing_key())
    except InvalidTokenError:
        raise unauthorized() from None


ActorId = Annotated[UUID, Depends(get_actor_id)]


async def get_current_user(actor_id: ActorId, db: AuthSession) -> UserModel:
    user = await db.get(UserModel, actor_id)
    if user is None:
        raise unauthorized()
    return user


CurrentUser = Annotated[UserModel, Depends(get_current_user)]


@router.post(
    "/register",
    status_code=201,
    response_model=User,
    responses={409: {"model": ErrorResponse}},
)
async def register(credentials: Registration, db: AuthSession) -> UserModel:
    user = await service.register(db, credentials)
    if user is None:
        raise AuthError(409, "email_already_registered", "Email already registered")
    return user


@router.post("/login", responses={401: {"model": ErrorResponse}})
async def login(credentials: Credentials, db: AuthSession) -> TokenPair:
    pair = await service.login(db, credentials)
    if pair is None:
        raise AuthError(401, "invalid_credentials", "Invalid email or password")
    return pair


@router.post("/refresh", responses={401: {"model": ErrorResponse}})
async def refresh(body: RefreshRequest, db: AuthSession) -> TokenPair:
    pair = await service.refresh(db, body.refresh_token.get_secret_value())
    if pair is None:
        raise AuthError(401, "invalid_refresh_token", "Invalid refresh token")
    return pair


@router.post("/logout", status_code=204)
async def logout(body: RefreshRequest, db: AuthSession) -> None:
    await service.logout(db, body.refresh_token.get_secret_value())


@router.get("/me", response_model=User, responses={401: {"model": ErrorResponse}})
async def me(user: CurrentUser) -> UserModel:
    return user
