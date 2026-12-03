import asyncio
from collections.abc import AsyncIterator
from contextlib import aclosing
from secrets import token_hex, token_urlsafe
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient, Headers
from sqlalchemy import delete, select

from app.core.config import TestIsolationError
from app.core.isolation import verify_test_environment


def pytest_collection_finish(session: pytest.Session) -> None:
    if session.config.option.collectonly or session.testsfailed:
        return
    if not any(item.get_closest_marker("integration") for item in session.items):
        return

    try:
        asyncio.run(verify_test_environment())
    except TestIsolationError as error:
        pytest.exit(str(error), returncode=pytest.ExitCode.USAGE_ERROR)


@pytest.fixture(scope="session")
def migrated_database() -> None:
    # Alembic checks isolation on its own connection before applying any revision.
    command.upgrade(Config("alembic.ini"), "head")


@pytest_asyncio.fixture
async def ownership_client(
    migrated_database: None, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[AsyncClient, list[Headers]]]:
    from app.auth.models import RefreshTokenModel, UserModel
    from app.conversations.models import ConversationModel
    from app.db.base import get_db
    from app.knowledge.models import KnowledgeBaseModel
    from app.main import app
    from app.models import DocumentModel

    monkeypatch.setenv("AUTH_JWT_SECRET", token_hex(32))
    emails = [f"ownership-{uuid4().hex}@example.com" for _ in range(2)]
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            accounts = []
            for email in emails:
                credentials = {"email": email, "password": token_urlsafe(24)}
                assert (
                    await client.post("/auth/register", json=credentials)
                ).status_code == 201
                login = await client.post("/auth/login", json=credentials)
                assert login.status_code == 200
                token = login.json()["access_token"]
                accounts.append(Headers({"Authorization": f"Bearer {token}"}))
            yield client, accounts
    finally:
        async with aclosing(get_db()) as sessions:
            db = await anext(sessions)
            users = select(UserModel.id).where(UserModel.email.in_(emails))
            bases = select(KnowledgeBaseModel.id).where(
                KnowledgeBaseModel.owner_id.in_(users)
            )
            await db.execute(
                delete(ConversationModel).where(ConversationModel.owner_id.in_(users))
            )
            await db.execute(
                delete(DocumentModel).where(DocumentModel.knowledge_base_id.in_(bases))
            )
            await db.execute(
                delete(KnowledgeBaseModel).where(KnowledgeBaseModel.id.in_(bases))
            )
            await db.execute(
                delete(RefreshTokenModel).where(RefreshTokenModel.user_id.in_(users))
            )
            await db.execute(delete(UserModel).where(UserModel.id.in_(users)))
            await db.commit()


@pytest_asyncio.fixture
async def uploads(ownership_client):
    from app.documents.storage import get_storage
    from app.documents.uploads import document_session
    from app.models import DocumentModel
    from tests.integration.test_documents import create_base

    client, (owner, other) = ownership_client
    base = await create_base(client, owner)
    storage = get_storage()
    try:
        yield client, owner, other, base, f"/knowledge-bases/{base}/documents", storage
    finally:
        async with document_session() as db:
            keys = (
                await db.scalars(
                    select(DocumentModel.object_key).where(
                        DocumentModel.knowledge_base_id == base
                    )
                )
            ).all()
        for key in keys:
            await storage.delete(key)
