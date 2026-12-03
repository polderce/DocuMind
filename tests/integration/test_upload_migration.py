import asyncio
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.integration.test_documents import create_base

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

PREVIOUS_REVISION = "af7b9d23c041"
UPLOAD_REVISION = "8e04c88a37f1"


async def test_upload_migration_guards_upgrade_and_downgrade(ownership_client):
    from app.documents.uploads import document_session

    client, (owner, _) = ownership_client
    base = await create_base(client, owner)
    config = Config("alembic.ini")
    document_id = uuid4()

    async def insert_document(key_column: str) -> None:
        async with document_session() as db:
            await db.execute(
                text(
                    f"""
                    INSERT INTO documents (
                        id, knowledge_base_id, filename, {key_column}, content_type,
                        file_size, status, created_at, updated_at
                    ) VALUES (
                        :id, :base, 'migration.txt', 'synthetic', 'text/plain',
                        1, 'pending', now(), now()
                    )
                    """
                ),
                {"id": document_id, "base": base},
            )
            await db.commit()

    async def verify_and_remove(revision: str, column: str) -> None:
        async with document_session() as db:
            assert (
                await db.scalar(text("SELECT version_num FROM alembic_version"))
                == revision
            )
            row = await db.execute(
                text("SELECT * FROM documents WHERE id = :id"), {"id": document_id}
            )
            assert row.mappings().one()[column] == "synthetic"
            await db.execute(
                text("DELETE FROM documents WHERE id = :id"), {"id": document_id}
            )
            await db.commit()

    try:
        await asyncio.to_thread(command.downgrade, config, PREVIOUS_REVISION)
        await insert_document("storage_path")
        with pytest.raises(DBAPIError, match="Cannot change upload schema"):
            await asyncio.to_thread(command.upgrade, config, UPLOAD_REVISION)
        await verify_and_remove(PREVIOUS_REVISION, "storage_path")

        await asyncio.to_thread(command.upgrade, config, UPLOAD_REVISION)
        await insert_document("object_key")
        with pytest.raises(DBAPIError, match="Cannot change upload schema"):
            await asyncio.to_thread(command.downgrade, config, PREVIOUS_REVISION)
        await verify_and_remove(UPLOAD_REVISION, "object_key")
        await asyncio.to_thread(command.downgrade, config, PREVIOUS_REVISION)
    finally:
        async with document_session() as db:
            await db.execute(
                text("DELETE FROM documents WHERE id = :id"), {"id": document_id}
            )
            await db.commit()
        await asyncio.to_thread(command.upgrade, config, "head")
