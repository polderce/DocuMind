import asyncio
from contextlib import aclosing
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.integration
AUTH_REVISION = "ce82bd67a914"
OWNERSHIP_REVISION = "af7b9d23c041"


async def insert_legacy_document(document_id: UUID) -> None:
    from app.db.base import get_db

    async with aclosing(get_db()) as sessions:
        db = await anext(sessions)
        await db.execute(
            text(
                """
                INSERT INTO documents (
                    id, filename, storage_path, content_type, file_size, status,
                    created_at, updated_at
                ) VALUES (
                    :id, 'ownerless.txt', 'migration-test.txt', 'text/plain', 1,
                    'pending', now(), now()
                )
                """
            ),
            {"id": document_id},
        )
        await db.commit()


async def verify_rejected_upgrade(document_id: UUID) -> None:
    from app.db.base import get_db

    async with aclosing(get_db()) as sessions:
        db = await anext(sessions)
        assert await db.scalar(text("SELECT version_num FROM alembic_version")) == (
            AUTH_REVISION
        )
        assert await db.scalar(text("SELECT to_regclass('knowledge_bases')")) is None
        row = await db.execute(
            text("SELECT * FROM documents WHERE id = :id"), {"id": document_id}
        )
        legacy_document = row.mappings().one()
        assert "knowledge_base_id" not in legacy_document
        assert legacy_document["filename"] == "ownerless.txt"
        assert legacy_document["storage_path"] == "migration-test.txt"


async def remove_legacy_document(document_id: UUID) -> None:
    from app.db.base import get_db

    async with aclosing(get_db()) as sessions:
        db = await anext(sessions)
        await db.execute(
            text("DELETE FROM documents WHERE id = :id"), {"id": document_id}
        )
        await db.commit()


def test_ownership_migration_rejects_ownerless_documents(
    migrated_database: None,
) -> None:
    config = Config("alembic.ini")
    document_id = uuid4()

    # The guarded downgrade requires an empty, positively identified test database.
    command.downgrade(config, AUTH_REVISION)
    try:
        asyncio.run(insert_legacy_document(document_id))
        with pytest.raises(DBAPIError, match="Cannot add ownership"):
            command.upgrade(config, OWNERSHIP_REVISION)
        asyncio.run(verify_rejected_upgrade(document_id))
    finally:
        asyncio.run(remove_legacy_document(document_id))
        command.upgrade(config, "head")
