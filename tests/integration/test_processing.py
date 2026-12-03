import asyncio
import socket
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from io import BytesIO
from math import isfinite
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import pytest

from tests.doubles import FakeEmbedder

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture
def embedder():
    return FakeEmbedder(dimensions=1024)


async def upload(uploads, name: str = "sample.txt", data: bytes = b"sample") -> UUID:
    client, owner, _, _, path, _ = uploads
    response = await client.post(path, headers=owner, files={"file": (name, data)})
    assert response.status_code == 202
    assert response.json()["status"] == "pending"
    return UUID(response.json()["id"])


async def record(document_id: UUID):
    from app.documents.uploads import document_session
    from app.models import DocumentModel

    async with document_session() as db:
        return await db.get(DocumentModel, document_id)


async def chunks(document_id: UUID):
    from sqlalchemy import select

    from app.documents.uploads import document_session
    from app.models import DocumentChunkModel as Chunk

    async with document_session() as db:
        return list(
            await db.scalars(
                select(Chunk)
                .where(Chunk.document_id == document_id)
                .order_by(Chunk.ordinal)
            )
        )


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
import sys
import asyncio
from app.documents import worker
from tests.doubles import FakeEmbedder

class PausedEmbedder:
    async def embed(self, text):
        await asyncio.Event().wait()

worker.celery_app.conf.task_default_queue = sys.argv[1]
worker.worker_embedder = lambda: (
    PausedEmbedder() if sys.argv[2] == "True" else FakeEmbedder(dimensions=1024)
)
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
    assert len(await chunks(document_id)) == 1


async def test_concurrent_claim_and_expired_attempt_cannot_finish(uploads, embedder):
    from app.documents.processing import (
        _claim,
        _finish,
        process_document,
        reserve_dispatch,
    )

    document_id = await upload(uploads)
    assert await reserve_dispatch(document_id) == 0
    claims = await asyncio.gather(_claim(document_id, 0), _claim(document_id, 0))
    assert [row.processing_attempts for row in claims if row is not None] == [1]
    assert claims.count(None) == 1
    await expire_schedule(document_id)
    await _finish(document_id, 1, artifacts=BytesIO())
    assert (await record(document_id)).status == "processing"
    assert await reserve_dispatch(document_id) is None
    await expire_schedule(document_id)
    assert await reserve_dispatch(document_id) == 1

    async def embed(text):
        await _finish(document_id, 1, artifacts=BytesIO())
        assert (await record(document_id)).status == "processing"
        assert await chunks(document_id) == []
        return await embedder.embed(text)

    await process_document(document_id, 1, embedder=Mock(embed=embed))
    assert (await record(document_id)).status == "completed"
    assert len(await chunks(document_id)) == 1


def pdf_fixture(*pages: str) -> bytes:
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    for text in pages:
        page = writer.add_blank_page(width=200, height=200)
        if text:
            page[NameObject("/Resources")] = DictionaryObject(
                {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
            )
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 12 150 Td ({text}) Tj ET".encode("ascii"))
            page.replace_contents(stream)
    with BytesIO() as data:
        writer.write(data)
        return data.getvalue()


async def test_supported_documents_publish_source_linked_vectors(uploads, embedder):
    from app.core.config import get_settings
    from app.documents.processing import process_document, reserve_dispatch

    async def verify(name, data, sources):
        document_id = await upload(uploads, name, data)
        assert await reserve_dispatch(document_id) == 0
        await process_document(document_id, 0, embedder=embedder)
        assert (await record(document_id)).status == "completed"
        rows = await chunks(document_id)
        assert [row.ordinal for row in rows] == list(range(len(rows)))
        assert {row.page_number for row in rows} == set(sources)
        for page, source in sources.items():
            assert (
                "".join(row.text for row in rows if row.page_number == page) == source
            )
        for row in rows:
            assert row.document_id == document_id
            assert (
                row.text == sources[row.page_number][row.start_offset : row.end_offset]
            )
            assert len(row.text.encode()) <= get_settings().EMBEDDING_CHUNK_BYTES
            assert len(row.embedding) == 1024
            assert all(map(isfinite, row.embedding)) and any(row.embedding)
        return document_id

    text = "Синтетический текст 🧪\n" * 60
    txt_id = await verify("sample.txt", text.encode(), {None: text})
    assert len(await chunks(txt_id)) > 1
    pdf_id = await verify(
        "sample.pdf",
        pdf_fixture("Synthetic first page", "", "Synthetic third page"),
        {1: "Synthetic first page", 3: "Synthetic third page"},
    )
    client, owner, _, base, *_ = uploads
    assert (
        await client.delete(f"/documents/{txt_id}", headers=owner)
    ).status_code == 204
    assert await chunks(txt_id) == []
    assert (
        await client.delete(f"/knowledge-bases/{base}?confirm=true", headers=owner)
    ).status_code == 204
    assert await chunks(pdf_id) == []


@pytest.mark.parametrize(
    "kind", ["blank_pdf", "corrupt_pdf", "invalid_txt", "blank_txt"]
)
async def test_invalid_stored_content_fails_without_embeddings(uploads, kind):
    from app.documents.processing import process_document, reserve_dispatch

    _, _, _, _, _, storage = uploads
    name, data, replacement = {
        "blank_pdf": ("blank.pdf", pdf_fixture(""), None),
        "corrupt_pdf": ("corrupt.pdf", pdf_fixture("Synthetic"), b"broken PDF"),
        "invalid_txt": ("invalid.txt", b"sample", b"\xff"),
        "blank_txt": ("blank.txt", b"  \t\r\n", None),
    }[kind]
    document_id = await upload(uploads, name, data)
    if replacement:
        row = await record(document_id)
        tampered = replacement.ljust(row.file_size, b" ")
        with BytesIO(tampered) as file:
            await storage.put(row.object_key, file, len(tampered), row.content_type)
    embed = AsyncMock()
    assert await reserve_dispatch(document_id) == 0
    await process_document(document_id, 0, embedder=Mock(embed=embed))
    result = await record(document_id)
    assert (result.status, result.processing_attempts) == ("failed", 1)
    assert result.error_message == "Document has invalid content or no extractable text"
    assert result.processing_due_at is None
    assert await chunks(document_id) == []
    embed.assert_not_awaited()


async def test_processing_retry_backoff_and_exhaustion(uploads, embedder, caplog):
    from app.documents import processing

    good = await embedder.embed("first chunk")
    failure = RuntimeError("private document content")
    stub = Mock(embed=AsyncMock(side_effect=[good, failure] * 3))
    document_id = await upload(uploads, data=b"x" * 2050)
    for previous_attempts, delay in enumerate((5, 10, None)):
        assert await processing.reserve_dispatch(document_id) == previous_attempts
        await processing.process_document(document_id, previous_attempts, embedder=stub)
        assert await chunks(document_id) == []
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
    await processing.process_document(document_id, 3, embedder=stub)
    assert stub.embed.await_count == 6
    client, owner, other, *_ = uploads
    url = f"/documents/{document_id}"
    public = (await client.get(url, headers=owner)).json()
    assert public["status"] == "failed"
    assert public["error_message"] == "Document processing failed"
    assert "private document content" not in caplog.text
    assert (await client.post(f"{url}/reprocess", headers=other)).status_code == 404
    assert (await record(document_id)).status == "failed"
    responses = await asyncio.gather(
        *(client.post(f"{url}/reprocess", headers=owner) for _ in range(2))
    )
    assert sorted(response.status_code for response in responses) == [202, 409]
    accepted = next(response for response in responses if response.status_code == 202)
    assert accepted.headers["Location"] == url
    assert accepted.json()["status"] == "pending"
    assert accepted.json()["error_message"] is None
    assert await processing.reserve_dispatch(document_id) == 4
    await processing.process_document(document_id, 3, embedder=stub)
    assert stub.embed.await_count == 6
    await processing.process_document(document_id, 4, embedder=embedder)
    original = await chunks(document_id)
    assert len(original) == 2
    await processing.process_document(document_id, 4, embedder=stub)
    assert [row.id for row in await chunks(document_id)] == [row.id for row in original]
    assert (await record(document_id)).status == "completed"


@pytest.mark.parametrize("delete_base", [False, True])
async def test_deletion_marker_blocks_worker_and_recovery(
    uploads, embedder, monkeypatch, delete_base
):
    from app.documents import processing
    from app.documents.storage import StorageError

    client, owner, _, base, _, storage = uploads
    document_id = await upload(uploads)
    started = asyncio.Event()
    resume = asyncio.Event()

    async def paused_embed(text):
        started.set()
        await resume.wait()
        return await embedder.embed(text)

    assert await processing.reserve_dispatch(document_id) == 0
    task = asyncio.create_task(
        processing.process_document(document_id, 0, embedder=Mock(embed=paused_embed))
    )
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
        response = await client.post(
            f"/documents/{document_id}/reprocess", headers=owner
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "deletion_in_progress"
    finally:
        resume.set()
        await asyncio.wait_for(task, 5)
    assert (await record(document_id)).status == "processing"
    assert await chunks(document_id) == []
    await expire_schedule(document_id)
    assert await processing.reserve_dispatch(document_id) is None
    assert (await record(document_id)).status == "processing"
    assert (await client.delete(url, headers=owner)).status_code == 204
    await processing.process_document(document_id, 1, embedder=embedder)
    assert await record(document_id) is None


async def test_processing_migration_preserves_documents_and_guards_downgrade(uploads):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import update
    from sqlalchemy.exc import DBAPIError

    from app.documents.processing import _claim, reserve_dispatch
    from app.documents.uploads import document_session
    from app.models import DocumentModel

    config = Config("alembic.ini")
    document_id = await upload(uploads)
    original = await record(document_id)
    assert original.processing_attempts == 0 and original.processing_due_at is None
    assert await reserve_dispatch(document_id) == 0
    assert (await _claim(document_id, 0)).processing_attempts == 1
    try:
        with pytest.raises(DBAPIError, match="Cannot remove scheduling"):
            await asyncio.to_thread(command.downgrade, config, "1f0a92bc4d73")
        async with document_session() as db:
            await db.execute(
                update(DocumentModel)
                .where(DocumentModel.id == document_id)
                .values(status="completed", processing_due_at=None)
            )
            await db.commit()
        await asyncio.to_thread(command.downgrade, config, "1f0a92bc4d73")
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")
    restored = await record(document_id)
    assert restored.status == "pending" and restored.accepted_at == original.accepted_at
    assert restored.object_key == original.object_key
    assert restored.processing_attempts == 0 and restored.processing_due_at is None
