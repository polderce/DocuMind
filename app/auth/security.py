import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from jwt import InvalidTokenError
from starlette.concurrency import run_in_threadpool

from app.core.http import ApiError

ACCESS_LIFETIME = timedelta(minutes=10)
REFRESH_LIFETIME = timedelta(days=30)
ISSUER = "documind"
AUDIENCE = "documind-api"
ALGORITHM = "HS256"

_hasher = PasswordHasher()
_dummy_hash = _hasher.hash(os.urandom(32))


class AuthUnavailable(ApiError):
    def __init__(self) -> None:
        super().__init__(503, "auth_unavailable", "Authentication unavailable")


def get_signing_key() -> bytes:
    try:
        key = bytes.fromhex(os.environ.get("AUTH_JWT_SECRET", ""))
    except ValueError:
        raise AuthUnavailable from None
    if len(key) < 32:
        raise AuthUnavailable
    return key


async def hash_password(password: str) -> str:
    return await run_in_threadpool(_hasher.hash, password)


async def verify_password(password: str, stored_hash: str | None) -> bool:
    try:
        await run_in_threadpool(_hasher.verify, stored_hash or _dummy_hash, password)
    except VerifyMismatchError:
        return False
    return stored_hash is not None


def issue_access_token(user_id: UUID, now: datetime, key: bytes) -> str:
    return jwt.encode(
        {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "sub": str(user_id),
            "iat": now,
            "exp": now + ACCESS_LIFETIME,
            "jti": str(uuid4()),
            "token_use": "access",
        },
        key,
        algorithm=ALGORITHM,
    )


def access_subject(token: str, key: bytes) -> UUID:
    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=[ALGORITHM],
            issuer=ISSUER,
            audience=AUDIENCE,
            options={
                "require": ["iss", "aud", "sub", "iat", "exp", "token_use"],
                "strict_aud": True,
            },
        )
        if (
            claims["token_use"] == "access"
            and type(claims["iat"]) is int
            and type(claims["exp"]) is int
            and claims["exp"] - claims["iat"] == ACCESS_LIFETIME.total_seconds()
        ):
            return UUID(claims["sub"])
    except InvalidTokenError, TypeError, ValueError, OverflowError:
        pass
    raise InvalidTokenError("Invalid access token")


def utc_now() -> datetime:
    return datetime.now(UTC)
