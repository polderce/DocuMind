import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import aclosing
from datetime import timedelta
from hashlib import sha256
from secrets import token_hex, token_urlsafe
from uuid import uuid4

import jwt
import pytest
import pytest_asyncio
from argon2 import PasswordHasher
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import delete, select, update

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def auth_client(
    migrated_database: None, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[AsyncClient, dict[str, str], bytes]]:
    from app.auth.models import RefreshTokenModel, UserModel
    from app.db.base import get_db
    from app.main import app

    secret = token_hex(32)
    monkeypatch.setenv("AUTH_JWT_SECRET", secret)
    credentials = {
        "email": f"auth-{uuid4().hex}@example.com",
        "password": f"  {token_urlsafe(24)} Я  ",
    }
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            yield client, credentials, bytes.fromhex(secret)
    finally:
        async with aclosing(get_db()) as sessions:
            db = await anext(sessions)
            user_ids = select(UserModel.id).where(
                UserModel.email == credentials["email"]
            )
            await db.execute(
                delete(RefreshTokenModel).where(RefreshTokenModel.user_id.in_(user_ids))
            )
            await db.execute(
                delete(UserModel).where(UserModel.email == credentials["email"])
            )
            await db.commit()


def assert_error(response: Response, status: int, code: str) -> None:
    assert response.status_code == status
    error = response.json()["error"]
    assert set(error) == {"code", "message", "request_id"}
    assert error["code"] == code
    assert error["request_id"] == response.headers["X-Request-ID"]


async def test_identity_authentication_and_hashes(auth_client) -> None:
    from app.auth.models import RefreshTokenModel, UserModel
    from app.db.base import get_db

    client, credentials, _ = auth_client
    registered = await client.post(
        "/auth/register",
        json=credentials | {"email": f" {credentials['email'].upper()} "},
    )
    assert registered.status_code == 201
    user = registered.json()
    assert set(user) == {"id", "email", "created_at"}
    assert user["email"] == credentials["email"]
    assert_error(
        await client.post("/auth/register", json=credentials),
        409,
        "email_already_registered",
    )
    for invalid in (
        credentials | {"password": credentials["password"].strip()},
        credentials | {"email": f"unknown-{uuid4().hex}@example.com"},
    ):
        assert_error(
            await client.post("/auth/login", json=invalid), 401, "invalid_credentials"
        )
    denied = await client.get("/auth/me")
    assert_error(denied, 401, "invalid_access_token")
    assert denied.headers["WWW-Authenticate"] == "Bearer"

    login = await client.post("/auth/login", json=credentials)
    assert login.status_code == 200
    assert login.headers["Cache-Control"] == "no-store"
    tokens = login.json()
    assert set(tokens) == {
        "access_token",
        "token_type",
        "expires_in",
        "refresh_token",
        "refresh_expires_at",
    }
    assert tokens["token_type"] == "bearer"
    assert tokens["expires_in"] == 600
    me = await client.get(
        "/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}
    )
    assert me.status_code == 200
    assert me.json() == user

    async with aclosing(get_db()) as sessions:
        db = await anext(sessions)
        stored_user = await db.scalar(
            select(UserModel).where(UserModel.email == credentials["email"])
        )
        stored_token = await db.scalar(
            select(RefreshTokenModel).where(RefreshTokenModel.user_id == stored_user.id)
        )
        assert stored_user.password_hash.startswith("$argon2id$")
        assert PasswordHasher().verify(
            stored_user.password_hash, credentials["password"]
        )
        assert (
            stored_token.token_hash == sha256(tokens["refresh_token"].encode()).digest()
        )
        assert stored_token.id == stored_token.family_id
        assert stored_token.expires_at - stored_token.created_at == timedelta(days=30)


async def test_jwt_validation_and_expiry(auth_client) -> None:
    from app.auth.security import (
        ALGORITHM,
        AUDIENCE,
        ISSUER,
        issue_access_token,
        utc_now,
    )

    client, credentials, key = auth_client
    assert (await client.post("/auth/register", json=credentials)).status_code == 201
    token = (await client.post("/auth/login", json=credentials)).json()["access_token"]
    claims = jwt.decode(
        token, key, algorithms=[ALGORITHM], audience=AUDIENCE, issuer=ISSUER
    )
    assert claims["token_use"] == "access"
    assert claims["exp"] - claims["iat"] == 600
    expired = issue_access_token(uuid4(), utc_now() - timedelta(minutes=11), key)
    for rejected in (
        expired,
        jwt.encode(claims, bytes.fromhex(token_hex(32)), algorithm=ALGORITHM),
        jwt.encode(claims | {"aud": "foreign"}, key, algorithm=ALGORITHM),
        jwt.encode(claims | {"iss": "foreign"}, key, algorithm=ALGORITHM),
        jwt.encode(claims | {"sub": "not-uuid"}, key, algorithm=ALGORITHM),
        jwt.encode(claims | {"token_use": "refresh"}, key, algorithm=ALGORITHM),
        jwt.encode(
            {k: v for k, v in claims.items() if k != "exp"}, key, algorithm=ALGORITHM
        ),
        jwt.encode(claims, key + key, algorithm="HS512"),
    ):
        response = await client.get(
            "/auth/me", headers={"Authorization": f"Bearer {rejected}"}
        )
        assert_error(response, 401, "invalid_access_token")
        assert response.headers["WWW-Authenticate"] == "Bearer"
        assert rejected not in response.text


async def test_concurrent_refresh_revokes_only_the_reused_family(auth_client) -> None:
    client, credentials, _ = auth_client
    assert (await client.post("/auth/register", json=credentials)).status_code == 201
    first = (await client.post("/auth/login", json=credentials)).json()
    other = (await client.post("/auth/login", json=credentials)).json()
    body = {"refresh_token": first["refresh_token"]}
    responses = await asyncio.gather(
        client.post("/auth/refresh", json=body),
        client.post("/auth/refresh", json=body),
    )
    accepted, refused = sorted(responses, key=lambda response: response.status_code)
    assert accepted.status_code == 200
    assert_error(refused, 401, "invalid_refresh_token")
    rotated = accepted.json()
    assert rotated["refresh_token"] != first["refresh_token"]
    assert rotated["access_token"] != first["access_token"]
    assert rotated["refresh_expires_at"] == first["refresh_expires_at"]
    assert_error(
        await client.post(
            "/auth/refresh", json={"refresh_token": rotated["refresh_token"]}
        ),
        401,
        "invalid_refresh_token",
    )
    assert (
        await client.post(
            "/auth/refresh", json={"refresh_token": other["refresh_token"]}
        )
    ).status_code == 200


async def test_logout_serializes_with_refresh_and_keeps_access_jwt_valid(
    auth_client,
) -> None:
    client, credentials, _ = auth_client
    assert (await client.post("/auth/register", json=credentials)).status_code == 201
    tokens = (await client.post("/auth/login", json=credentials)).json()
    body = {"refresh_token": tokens["refresh_token"]}
    logout, refresh = await asyncio.gather(
        client.post("/auth/logout", json=body),
        client.post("/auth/refresh", json=body),
    )
    assert logout.status_code == 204
    assert logout.content == b""
    if refresh.status_code == 200:
        assert_error(
            await client.post(
                "/auth/refresh", json={"refresh_token": refresh.json()["refresh_token"]}
            ),
            401,
            "invalid_refresh_token",
        )
    else:
        assert_error(refresh, 401, "invalid_refresh_token")
    assert_error(
        await client.post("/auth/refresh", json=body), 401, "invalid_refresh_token"
    )
    assert (await client.post("/auth/logout", json=body)).status_code == 204
    assert (
        await client.post("/auth/logout", json={"refresh_token": token_urlsafe(32)})
    ).status_code == 204
    assert (
        await client.get(
            "/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}
        )
    ).status_code == 200


async def test_refresh_expiration(auth_client) -> None:
    from app.auth.models import RefreshTokenModel
    from app.auth.security import utc_now
    from app.db.base import get_db

    client, credentials, _ = auth_client
    assert (await client.post("/auth/register", json=credentials)).status_code == 201
    tokens = (await client.post("/auth/login", json=credentials)).json()
    token_hash = sha256(tokens["refresh_token"].encode()).digest()
    async with aclosing(get_db()) as sessions:
        db = await anext(sessions)
        await db.execute(
            update(RefreshTokenModel)
            .where(RefreshTokenModel.token_hash == token_hash)
            .values(expires_at=utc_now() - timedelta(seconds=1))
        )
        await db.commit()

    body = {"refresh_token": tokens["refresh_token"]}
    assert_error(
        await client.post("/auth/refresh", json=body), 401, "invalid_refresh_token"
    )
    assert (await client.post("/auth/logout", json=body)).status_code == 204


async def test_validation_and_diagnostics_do_not_echo_credentials(
    auth_client, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.auth import service
    from app.db.base import DatabaseFailure

    client, credentials, _ = auth_client
    token = token_urlsafe(32)
    other_secret = token_urlsafe(32)
    caplog.set_level(logging.DEBUG)

    async def broken_login(*args):
        try:
            raise RuntimeError(f"{credentials['password']} {token} {other_secret}")
        except RuntimeError as error:
            raise DatabaseFailure(unavailable=True) from error

    monkeypatch.setattr(service, "login", broken_login)
    for response, status, code in (
        (
            await client.post(
                "/auth/register", json=credentials | {"unexpected": token}
            ),
            422,
            "validation_error",
        ),
        (
            await client.post(
                "/auth/register", json=credentials | {"password": "short-password"}
            ),
            422,
            "validation_error",
        ),
        (
            await client.post(
                "/auth/register",
                content=b'{"password": "\\ud800"}',
                headers={"Content-Type": "application/json"},
            ),
            422,
            "validation_error",
        ),
        (
            await client.post("/auth/refresh", json={"wrong_field": token}),
            422,
            "validation_error",
        ),
        (
            await client.post("/auth/login", json=credentials),
            503,
            "database_unavailable",
        ),
    ):
        assert_error(response, status, code)
        for value in (credentials["password"], token, other_secret):
            assert value not in response.text
            assert value not in str(response.headers)
            assert value not in caplog.text
