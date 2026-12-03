import logging
from contextlib import asynccontextmanager
from secrets import token_bytes
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.asyncio

RAW_ERROR = "private driver error details"
FAKE_URL = "postgresql://test-user:fake-password@db.invalid/documents"
SQL = "SELECT private_column FROM documents WHERE id = $1"
PARAMETER = "private document metadata"
CLIENT_ID = "untrusted-client-id"
DRIVER_MESSAGE = f"{RAW_ERROR} {FAKE_URL} {SQL} {PARAMETER}"


def bearer_headers(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    from app.auth.security import issue_access_token, utc_now

    key = token_bytes(32)
    monkeypatch.setenv("AUTH_JWT_SECRET", key.hex())
    token = issue_access_token(uuid4(), utc_now(), key)
    return {"Authorization": f"Bearer {token}"}


def assert_safe_failure(
    response: Response,
    caplog: pytest.LogCaptureFixture,
    *,
    status_code: int,
    detail: str,
    method: str,
    route: str,
    database_error: bool = True,
) -> str:
    assert response.status_code == status_code
    request_id = response.headers["X-Request-ID"]
    if route == "/":
        assert response.json() == {"detail": detail}
    else:
        code = "database_unavailable" if status_code == 503 else "internal_error"
        assert response.json() == {
            "error": {"code": code, "message": detail, "request_id": request_id}
        }
    assert UUID(request_id).version == 4
    records = [record for record in caplog.records if record.name == "app.main"]
    assert len(records) == 1
    assert records[0].exc_info is None
    if database_error:
        assert records[0].getMessage() == (
            f"database_failure request_id={request_id} method={method} "
            f"route={route} status={status_code}"
        )
    else:
        assert records[0].getMessage() == (
            f"api_failure request_id={request_id} method={method} route={route}"
        )
    for value in (RAW_ERROR, FAKE_URL, "fake-password", SQL, PARAMETER, CLIENT_ID):
        assert value not in str(response.headers)
        assert value not in response.text
        assert value not in caplog.text
    return request_id


@pytest.mark.parametrize(
    "error_type", [ConnectionRefusedError, asyncpg.InvalidPasswordError]
)
async def test_connection_failure_is_safe(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error_type: type[Exception],
) -> None:
    from app.db import base
    from app.main import app

    headers = bearer_headers(monkeypatch)
    connect = AsyncMock(side_effect=error_type(DRIVER_MESSAGE))
    monkeypatch.setattr(asyncpg, "connect", connect)
    caplog.set_level(logging.DEBUG)
    assert base._engine.echo is False
    assert base._engine.pool.echo is False
    assert base._engine.sync_engine.hide_parameters is True

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        request_ids = set()
        for path in ("/", "/documents/"):
            caplog.clear()
            response = await client.get(
                path, headers=headers | {"X-Request-ID": CLIENT_ID}
            )
            request_ids.add(
                assert_safe_failure(
                    response,
                    caplog,
                    status_code=503,
                    detail="Database unavailable",
                    method="GET",
                    route=path,
                )
            )
    assert len(request_ids) == 2
    assert connect.await_count == 2


@pytest.mark.parametrize(
    ("operation", "status_code", "detail"),
    [
        ("read", 503, "Database unavailable"),
        ("commit", 500, "Internal server error"),
        ("close", 503, "Database unavailable"),
        ("unexpected", 500, "Internal server error"),
    ],
)
async def test_session_failure_is_safe(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    operation: str,
    status_code: int,
    detail: str,
) -> None:
    from app.db import base
    from app.main import app

    headers = bearer_headers(monkeypatch)
    connection = AsyncMock()
    session = AsyncMock(spec=AsyncSession)
    session.get.return_value = SimpleNamespace(id=uuid4())
    isolation_check = AsyncMock()
    driver_error = RuntimeError(DRIVER_MESSAGE)
    connectivity_error = DBAPIError(
        SQL, (PARAMETER,), driver_error, connection_invalidated=True
    )
    if operation == "read":
        session.execute.side_effect = connectivity_error
    elif operation == "commit":
        session.commit.side_effect = IntegrityError(SQL, (PARAMETER,), driver_error)
    elif operation == "unexpected":
        session.execute.side_effect = driver_error

    @asynccontextmanager
    async def open_connection():
        yield connection

    @asynccontextmanager
    async def open_session(*, bind):
        assert bind is connection
        isolation_check.assert_awaited_once_with(connection, base.settings)
        connection.rollback.assert_awaited_once()
        try:
            yield session
        finally:
            if operation == "close":
                raise connectivity_error

    monkeypatch.setattr(base, "_engine", SimpleNamespace(connect=open_connection))
    monkeypatch.setattr(base, "verify_test_isolation", isolation_check)
    monkeypatch.setattr(base, "_session_maker", open_session)
    caplog.set_level(logging.DEBUG)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        if operation == "commit":
            method, route = "POST", "/knowledge-bases"
            response = await client.post(
                route, json={"name": PARAMETER}, headers=headers
            )
        elif operation in {"read", "unexpected"}:
            method, route = "GET", "/documents/{document_id}"
            response = await client.get(f"/documents/{uuid4()}", headers=headers)
            session.execute.assert_awaited_once()
        else:
            method, route = "GET", "/"
            response = await client.get(route)

    assert_safe_failure(
        response,
        caplog,
        status_code=status_code,
        detail=detail,
        method=method,
        route=route,
        database_error=operation != "unexpected",
    )
