import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import InvalidTokenError

from app.auth import service
from app.auth.models import UserModel
from app.auth.schemas import (
    Credentials,
    RefreshRequest,
    Registration,
    TokenPair,
    User,
)
from app.auth.security import AuthUnavailable, access_subject, get_signing_key
from app.core.http import (
    ApiError,
    ApiRoute,
    DatabaseSession,
    ErrorResponse,
    error_response,
)

logger = logging.getLogger(__name__)
_bearer = HTTPBearer(auto_error=False)
_BEARER_CHALLENGE = {"WWW-Authenticate": "Bearer"}


async def handle_auth_unavailable(
    request: Request, error: AuthUnavailable
) -> JSONResponse:
    logger.error("auth_unavailable request_id=%s", request.state.request_id)
    return error_response(request, error)


router = APIRouter(
    prefix="/auth",
    tags=["auth"],
    route_class=ApiRoute,
    responses={
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)


def unauthorized() -> ApiError:
    return ApiError(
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


async def get_current_user(actor_id: ActorId, db: DatabaseSession) -> UserModel:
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
async def register(credentials: Registration, db: DatabaseSession) -> UserModel:
    user = await service.register(db, credentials)
    if user is None:
        raise ApiError(409, "email_already_registered", "Email already registered")
    return user


@router.post("/login", responses={401: {"model": ErrorResponse}})
async def login(credentials: Credentials, db: DatabaseSession) -> TokenPair:
    pair = await service.login(db, credentials)
    if pair is None:
        raise ApiError(401, "invalid_credentials", "Invalid email or password")
    return pair


@router.post("/refresh", responses={401: {"model": ErrorResponse}})
async def refresh(body: RefreshRequest, db: DatabaseSession) -> TokenPair:
    pair = await service.refresh(db, body.refresh_token.get_secret_value())
    if pair is None:
        raise ApiError(401, "invalid_refresh_token", "Invalid refresh token")
    return pair


@router.post("/logout", status_code=204)
async def logout(body: RefreshRequest, db: DatabaseSession) -> None:
    await service.logout(db, body.refresh_token.get_secret_value())


@router.get("/me", response_model=User, responses={401: {"model": ErrorResponse}})
async def me(user: CurrentUser) -> UserModel:
    return user
