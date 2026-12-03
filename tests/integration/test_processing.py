import asyncio
import socket
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def upload(uploads) -> UUID:
    client, owner, _, _, path, _ = uploads
    response = await client.post(
        path, headers=owner, files={"file": ("sample.txt", b"sample")}
    )
    assert response.status_code == 202
    assert response.json()["status"] == "pending"
    return UUID(response.json()["id"])


async def record(document_id: UUID):
    from app.documents.uploads import document_session
    from app.models import DocumentModel

    async with document_session() as db:
        return await db.get(DocumentModel, document_id)


async def expire_schedule(document_id: UUID) -> None:
    from sqlalchemy import func, update

    from app.documents.uploads import document_session
    from app.models import DocumentModel

    async with document_session() as db:
        await db.execute(
            update(DocumentModel)
            .where(DocumentModel.id == document_id)
            .values(
                processing_due_at=func.clock_timestamp() - timedelta(seconds=1),
                updated_at=DocumentModel.updated_at,
            )
        )
        await db.commit()


@asynccontextmanager
async def worker(
    queue: str, log_path: Path, *, pause: bool = False
) -> AsyncIterator[asyncio.subprocess.Process]:
    script = """
import asyncio
import sys
from app.documents import processing, worker

async def pause(document_id):
    await asyncio.Event().wait()

worker.celery_app.conf.task_default_queue = sys.argv[1]
if sys.argv[2] == "True":
    processing.process_stub = pause
worker.main()
"""
    with log_path.open("wb") as log:
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-c", script, queue, str(pause), stdout=log, stderr=log
        )
        try:
            yield process
        finally:
            if process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), 10)
                except TimeoutError:
                    process.kill()
                    await process.wait()


async def wait_for_status(document_id: UUID, status: str, process) -> None:
    async with asyncio.timeout(15):
        while (await record(document_id)).status != status:
            assert process.returncode is None, "Document worker exited"
            await asyncio.sleep(0.1)


async def test_broker_publication_worker_interruption_and_redelivery(
    uploads, monkeypatch, tmp_path, caplog
):
    from app.documents.broker import PROCESS_DOCUMENT, celery_app
    from app.documents.dispatch import dispatch_once, publish_document

    queue = f"documind.test.{uuid4().hex}"
    monkeypatch.setitem(celery_app.conf, "task_default_queue", queue)
    document_id = await upload(uploads)
    original = await record(document_id)
    with socket.socket() as blocked_endpoint:
        # A reserved port without a listener refuses the actual Redis connection.
        blocked_endpoint.bind(("127.0.0.1", 0))
        port = blocked_endpoint.getsockname()[1]

        def disconnected_publish(document_id: UUID, previous_attempts: int) -> None:
            with celery_app.connection_for_write(
                f"redis://127.0.0.1:{port}/0"
            ) as connection:
                celery_app.send_task(
                    PROCESS_DOCUMENT,
                    args=(str(document_id), previous_attempts),
                    connection=connection,
                )

        unavailable = Mock(wraps=disconnected_publish)
        await dispatch_once(unavailable)
        unavailable.assert_called_once_with(document_id, 0)
        await dispatch_once(unavailable)
        unavailable.assert_called_once()
    pending = await record(document_id)
    assert (pending.status, pending.processing_attempts) == ("pending", 0)
    assert pending.updated_at == original.updated_at
    assert "document_broker_unavailable" in caplog.text

    await expire_schedule(document_id)
    async with worker(queue, tmp_path / "interrupted.log", pause=True) as process:
        await dispatch_once()
        await wait_for_status(document_id, "processing", process)
        process.kill()
        await asyncio.wait_for(process.wait(), 5)
        assert process.returncode < 0

    interrupted = await record(document_id)
    assert interrupted.processing_attempts == 1
    await expire_schedule(document_id)
    await dispatch_once()
    recovered = await record(document_id)
    assert (recovered.status, recovered.processing_attempts) == ("pending", 1)
    assert recovered.processing_due_at - recovered.updated_at > timedelta(seconds=4)
    await expire_schedule(document_id)

    log_path = tmp_path / "restarted.log"
    async with worker(queue, log_path) as process:
        await asyncio.to_thread(publish_document, document_id, 0)
        await dispatch_once()
        await asyncio.to_thread(publish_document, document_id, 1)
        await wait_for_status(document_id, "completed", process)
        async with asyncio.timeout(10):
            while log_path.read_text().count("succeeded in") < 3:
                assert process.returncode is None, "Document worker exited"
                await asyncio.sleep(0.1)
    done = await record(document_id)
    assert done.processing_attempts == 2
    assert done.processing_due_at is None and done.error_message is None


async def test_concurrent_claim_and_expired_attempt_cannot_finish(uploads):
    from app.documents.processing import _claim, _finish, reserve_dispatch

    document_id = await upload(uploads)
    assert await reserve_dispatch(document_id) == 0
    claims = await asyncio.gather(_claim(document_id, 0), _claim(document_id, 0))
    assert claims.count(1) == claims.count(None) == 1
    await expire_schedule(document_id)
    await _finish(document_id, 1, failed=False)
    assert (await record(document_id)).status == "processing"
    assert await reserve_dispatch(document_id) is None
    await expire_schedule(document_id)
    assert await reserve_dispatch(document_id) == 1
    assert await _claim(document_id, 1) == 2
    await _finish(document_id, 1, failed=False)
    assert (await record(document_id)).status == "processing"
    await _finish(document_id, 2, failed=False)
    assert (await record(document_id)).status == "completed"


async def test_processing_retry_backoff_and_exhaustion(uploads, monkeypatch, caplog):
    from app.documents import processing

    stub = AsyncMock(side_effect=RuntimeError("private document content"))
    monkeypatch.setattr(processing, "process_stub", stub)
    document_id = await upload(uploads)
    for previous_attempts, delay in enumerate((5, 10, None)):
        assert await processing.reserve_dispatch(document_id) == previous_attempts
        await processing.process_document(document_id, previous_attempts)
        row = await record(document_id)
        assert row.processing_attempts == previous_attempts + 1
        if delay is None:
            assert row.status == "failed"
            assert row.processing_due_at is None
            assert row.error_message == "Document processing failed"
        else:
            assert row.status == "pending" and row.error_message is None
            remaining = row.processing_due_at - row.updated_at
            assert (
                timedelta(seconds=delay - 1) < remaining < timedelta(seconds=delay + 1)
            )
            assert await processing.reserve_dispatch(document_id) is None
            await expire_schedule(document_id)
    await processing.process_document(document_id, 3)
    assert stub.await_count == 3
    client, owner, *_ = uploads
    public = (await client.get(f"/documents/{document_id}", headers=owner)).json()
    assert public["status"] == "failed"
    assert public["error_message"] == "Document processing failed"
    assert "private document content" not in caplog.text


@pytest.mark.parametrize("delete_base", [False, True])
async def test_deletion_marker_blocks_worker_and_recovery(
    uploads, monkeypatch, delete_base
):
    from app.documents import processing
    from app.documents.storage import StorageError

    client, owner, _, base, _, storage = uploads
    document_id = await upload(uploads)
    started = asyncio.Event()
    resume = asyncio.Event()

    async def paused_stub(_):
        started.set()
        await resume.wait()

    monkeypatch.setattr(processing, "process_stub", paused_stub)
    assert await processing.reserve_dispatch(document_id) == 0
    task = asyncio.create_task(processing.process_document(document_id, 0))
    url = (
        f"/knowledge-bases/{base}?confirm=true"
        if delete_base
        else f"/documents/{document_id}"
    )
    try:
        await asyncio.wait_for(started.wait(), 5)
        with monkeypatch.context() as patch:
            patch.setattr(storage, "delete", AsyncMock(side_effect=StorageError))
            assert (await client.delete(url, headers=owner)).status_code == 503
    finally:
        resume.set()
        await asyncio.wait_for(task, 5)
    assert (await record(document_id)).status == "processing"
    await expire_schedule(document_id)
    assert await processing.reserve_dispatch(document_id) is None
    assert (await record(document_id)).status == "processing"
    assert (await client.delete(url, headers=owner)).status_code == 204
    await processing.process_document(document_id, 1)
    assert await record(document_id) is None


async def test_processing_migration_preserves_documents_and_guards_downgrade(uploads):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.exc import DBAPIError

    from app.documents.processing import _claim, _finish, reserve_dispatch

    config = Config("alembic.ini")
    document_id = await upload(uploads)
    original = await record(document_id)
    assert original.processing_attempts == 0 and original.processing_due_at is None
    assert await reserve_dispatch(document_id) == 0
    assert await _claim(document_id, 0) == 1
    try:
        with pytest.raises(DBAPIError, match="Cannot remove scheduling"):
            await asyncio.to_thread(command.downgrade, config, "1f0a92bc4d73")
        await _finish(document_id, 1, failed=False)
        await asyncio.to_thread(command.downgrade, config, "1f0a92bc4d73")
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")
    restored = await record(document_id)
    assert (
        restored.status == "completed" and restored.accepted_at == original.accepted_at
    )
    assert restored.object_key == original.object_key
    assert restored.processing_attempts == 0 and restored.processing_due_at is None
