import asyncio
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.test_auth import assert_error
from tests.integration.test_uploads import matching_rows

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def upload_file(client, path, owner):
    response = await client.post(
        path, headers=owner, files={"file": ("delete.txt", b"sample")}
    )
    assert response.status_code == 202
    return response.headers["Location"]


async def test_deletion_ownership_and_confirmation(uploads):
    from app.documents.storage import StorageError

    client, owner, other, base, path, storage = uploads
    base_path = f"/knowledge-bases/{base}"
    document = await upload_file(client, path, owner)
    (record,) = await matching_rows(base)

    assert_error(await client.delete(document, headers=other), 404, "not_found")
    assert_error(
        await client.delete(base_path, headers=other, params={"confirm": "true"}),
        404,
        "not_found",
    )
    for params in ({}, {"confirm": "false"}):
        assert_error(
            await client.delete(base_path, headers=owner, params=params),
            409,
            "confirmation_required",
        )
    assert_error(
        await client.delete(base_path, headers=owner, params={"confirm": "yes"}),
        422,
        "validation_error",
    )
    assert (await client.get(document + "/content", headers=owner)).content == b"sample"
    assert (await client.get(base_path, headers=owner)).json()[
        "deletion_state"
    ] == "active"

    for resource in (document, base_path):
        deleted = await client.delete(resource, headers=owner)
        assert deleted.status_code == 204 and deleted.content == b""
        assert_error(await client.delete(resource, headers=owner), 404, "not_found")
    assert not await matching_rows(base)
    with pytest.raises(StorageError):
        await storage.open(record.object_key)


async def test_partial_base_deletion_and_retry(uploads, monkeypatch, caplog):
    from app.documents.pending import pending_document_ids
    from app.documents.storage import StorageError
    from app.documents.uploads import document_session
    from app.models import DocumentModel

    client, owner, _, base, path, storage = uploads
    base_path = f"/knowledge-bases/{base}"
    documents = [await upload_file(client, path, owner) for _ in range(2)]
    rows = sorted(await matching_rows(base), key=lambda row: row.id)
    keys = [row.object_key for row in rows]
    original_delete = storage.delete
    paused = asyncio.Event()
    release = asyncio.Event()

    async def fail_second(key):
        if key == keys[1]:
            paused.set()
            await release.wait()
            raise StorageError(f"private diagnostic {key}")
        await original_delete(key)

    async with document_session() as db:
        assert {row.id for row in rows} <= set(await pending_document_ids(db))
        # An internal reservation also belongs to this cleanup.
        db.add(
            DocumentModel(
                id=UUID(int=(1 << 128) - 1),
                knowledge_base_id=base,
                filename="reservation.txt",
                object_key=f"documents/{uuid4().hex}",
                content_type="text/plain",
                file_size=1,
            )
        )
        await db.commit()
    object_delete = AsyncMock(side_effect=fail_second)
    monkeypatch.setattr(storage, "delete", object_delete)
    request = asyncio.create_task(
        client.delete(base_path, headers=owner, params={"confirm": "true"})
    )
    try:
        await asyncio.wait_for(paused.wait(), 10)
        assert (await client.get(base_path, headers=owner)).json()[
            "deletion_state"
        ] == "deleting"
        assert_error(
            await client.post(path, headers=owner, files={"file": ("new.txt", b"new")}),
            409,
            "deletion_in_progress",
        )
        assert_error(
            await client.patch(base_path, headers=owner, json={"name": "new"}),
            409,
            "deletion_in_progress",
        )
        for document in documents:
            assert (await client.get(document, headers=owner)).json()[
                "deletion_state"
            ] == "deleting"
            assert_error(
                await client.get(document + "/content", headers=owner),
                409,
                "deletion_in_progress",
            )
            assert_error(
                await client.delete(document, headers=owner),
                409,
                "deletion_in_progress",
            )
        listing = await client.get(
            "/documents/", headers=owner, params={"knowledge_base_id": base}
        )
        assert len(listing.json()) == 2
        assert all(doc["deletion_state"] == "deleting" for doc in listing.json())
        async with document_session() as db:
            assert not ({row.id for row in rows} & set(await pending_document_ids(db)))
    finally:
        release.set()
        try:
            failed = await asyncio.wait_for(request, 10)
        finally:
            monkeypatch.setattr(storage, "delete", original_delete)

    assert_error(failed, 503, "deletion_incomplete")
    assert keys[1] not in failed.text and keys[1] not in caplog.text
    remaining = await matching_rows(base)
    assert len(remaining) == 3 and set(keys) <= {row.object_key for row in remaining}
    with pytest.raises(StorageError):
        await storage.open(keys[0])
    stored = await storage.open(keys[1])
    stored.body.close()
    assert_error(
        await client.delete(base_path, headers=owner), 409, "confirmation_required"
    )
    retry_delete = AsyncMock(wraps=original_delete)
    monkeypatch.setattr(storage, "delete", retry_delete)
    retry = await client.delete(base_path, headers=owner, params={"confirm": "true"})
    assert retry.status_code == 204 and retry.content == b""
    assert {call.args[0] for call in retry_delete.await_args_list} == {
        row.object_key for row in remaining
    }
    assert not await matching_rows(base)
    with pytest.raises(StorageError):
        await storage.open(keys[1])


@pytest.mark.parametrize("finalize", [False, True])
async def test_document_deletion_database_failure(
    uploads, monkeypatch, finalize, caplog
):
    from app.documents.pending import pending_document_ids
    from app.documents.storage import StorageError
    from app.documents.uploads import document_session
    from app.models import DocumentModel

    client, owner, _, base, path, storage = uploads
    document = await upload_file(client, path, owner)
    (before,) = await matching_rows(base)
    commit = AsyncSession.commit

    async def fail_commit(session):
        marking = any(
            isinstance(row, DocumentModel) and row.deletion_started_at is not None
            for row in session.dirty
        )
        if (finalize and session.deleted) or (not finalize and marking):
            raise OperationalError("private query", None, OSError("private diagnostic"))
        await commit(session)

    delete_object = AsyncMock(wraps=storage.delete)
    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "commit", fail_commit)
        patch.setattr(storage, "delete", delete_object)
        failed = await client.delete(document, headers=owner)
    assert_error(failed, 503, "deletion_incomplete")
    assert "private diagnostic" not in failed.text + caplog.text
    assert before.object_key not in failed.text + caplog.text
    (after,) = await matching_rows(base)
    assert after.object_key == before.object_key
    async with document_session() as db:
        pending = await pending_document_ids(db)

    if finalize:
        assert after.deletion_started_at is not None and before.id not in pending
        delete_object.assert_awaited_once_with(before.object_key)
        with pytest.raises(StorageError):
            await storage.open(before.object_key)
        assert (await client.get(document, headers=owner)).json()[
            "deletion_state"
        ] == "deleting"
        assert_error(
            await client.get(document + "/content", headers=owner),
            409,
            "deletion_in_progress",
        )
    else:
        assert after.deletion_started_at is None and before.id in pending
        delete_object.assert_not_awaited()
        assert (
            await client.get(document + "/content", headers=owner)
        ).content == b"sample"
    assert (await client.delete(document, headers=owner)).status_code == 204
    assert not await matching_rows(base)
    with pytest.raises(StorageError):
        await storage.open(before.object_key)


async def test_base_deletion_waits_for_inflight_put(uploads, monkeypatch):
    from app import deletion
    from app.documents.storage import StorageError

    client, owner, _, base, path, storage = uploads
    writing = asyncio.Event()
    locking = asyncio.Event()
    release = asyncio.Event()
    put = storage.put
    lock_base = deletion.require_owned_base

    async def paused_put(*args):
        writing.set()
        await release.wait()
        await put(*args)

    async def observe_lock(*args, **kwargs):
        locking.set()
        return await lock_base(*args, **kwargs)

    monkeypatch.setattr(storage, "put", paused_put)
    monkeypatch.setattr(deletion, "require_owned_base", observe_lock)
    upload = asyncio.create_task(upload_file(client, path, owner))
    removal = None
    try:
        await asyncio.wait_for(writing.wait(), 10)
        (reservation,) = await matching_rows(base)
        assert reservation.accepted_at is None
        removal = asyncio.create_task(
            client.delete(
                f"/knowledge-bases/{base}", headers=owner, params={"confirm": "true"}
            )
        )
        await asyncio.wait_for(locking.wait(), 10)
        done, _ = await asyncio.wait({removal}, timeout=0.1)
        assert not done
    finally:
        release.set()
        document = await asyncio.wait_for(upload, 10)
        if removal is not None:
            response = await asyncio.wait_for(removal, 10)
    assert response.status_code == 204
    assert_error(await client.get(document, headers=owner), 404, "not_found")
    with pytest.raises(StorageError):
        await storage.open(reservation.object_key)


async def test_deletion_migration_preserves_rows_and_guards_markers(uploads):
    from app.documents.uploads import document_session
    from app.knowledge.models import KnowledgeBaseModel
    from app.models import DocumentModel
    from app.models.document import get_utc_now

    client, owner, _, base, path, _ = uploads
    await upload_file(client, path, owner)
    (before,) = await matching_rows(base)
    config = Config("alembic.ini")
    previous_revision = "8e04c88a37f1"
    deletion_revision = "1f0a92bc4d73"

    async def set_marker(model, row_id, marked):
        async with document_session() as db:
            await db.execute(
                update(model)
                .where(model.id == row_id)
                .values(deletion_started_at=get_utc_now() if marked else None)
            )
            await db.commit()

    try:
        await asyncio.to_thread(command.downgrade, config, previous_revision)
        async with document_session() as db:
            columns = await db.scalars(
                text(
                    "SELECT table_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND column_name = 'deletion_started_at'"
                )
            )
            assert not columns.all()
        await asyncio.to_thread(command.upgrade, config, deletion_revision)
        async with document_session() as db:
            snapshot = (
                await db.execute(
                    select(
                        DocumentModel.id,
                        DocumentModel.object_key,
                        DocumentModel.accepted_at,
                        DocumentModel.deletion_started_at,
                    ).where(DocumentModel.knowledge_base_id == base)
                )
            ).one()
        assert snapshot == (
            before.id,
            before.object_key,
            before.accepted_at,
            None,
        )
        for model, row_id in ((DocumentModel, before.id), (KnowledgeBaseModel, base)):
            await set_marker(model, row_id, True)
            with pytest.raises(DBAPIError, match="Cannot remove deletion markers"):
                await asyncio.to_thread(command.downgrade, config, previous_revision)
            async with document_session() as db:
                assert (
                    await db.scalar(text("SELECT version_num FROM alembic_version"))
                    == deletion_revision
                )
                assert (
                    await db.scalar(
                        select(model.deletion_started_at).where(model.id == row_id)
                    )
                    is not None
                )
            await set_marker(model, row_id, False)
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")
