import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta
from http.client import HTTPConnection
from io import BytesIO
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.test_auth import assert_error
from tests.integration.test_documents import create_base

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def uploads(ownership_client):
    from app.documents.storage import get_storage
    from app.documents.uploads import document_session
    from app.models import DocumentModel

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


def pdf_bytes(*, pages: int = 1, text: bool = False, encrypted: bool = False) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        page = writer.add_blank_page(80, 80)
        if text:
            stream = DecodedStreamObject()
            stream.set_data(b"BT /F1 12 Tf 10 40 Td (Synthetic) Tj ET")
            page[NameObject("/Contents")] = stream
            page[NameObject("/Resources")] = DictionaryObject(
                {
                    NameObject("/Font"): DictionaryObject(
                        {
                            NameObject("/F1"): DictionaryObject(
                                {
                                    NameObject("/Type"): NameObject("/Font"),
                                    NameObject("/Subtype"): NameObject("/Type1"),
                                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                                }
                            )
                        }
                    )
                }
            )
    if encrypted:
        writer.encrypt("sample")
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


async def matching_rows(base):
    from app.documents.uploads import document_session
    from app.models import DocumentModel

    async with document_session() as db:
        return (
            await db.scalars(
                select(DocumentModel).where(DocumentModel.knowledge_base_id == base)
            )
        ).all()


def anonymous_read(key: str) -> int:
    from app.core.config import get_settings

    settings = get_settings()
    connection = HTTPConnection(settings.TEST_S3_ENDPOINT.removeprefix("http://"))
    try:
        connection.request("GET", f"/{settings.TEST_S3_BUCKET}/{key}")
        with connection.getresponse() as response:
            return response.status
    finally:
        connection.close()


async def test_private_upload_and_download(uploads, caplog):
    client, owner, other, base, path, _ = uploads
    schema = (await client.get("/openapi.json")).json()["paths"]
    upload_schema = schema["/knowledge-bases/{knowledge_base_id}/documents"]["post"]
    assert "multipart/form-data" in upload_schema["requestBody"]["content"]
    specimens = (
        ("sample.PDF", pdf_bytes(text=True), "application/pdf"),
        ("blank.pdf", pdf_bytes(), "application/pdf"),
        ("пример.TXT", "кириллица".encode(), "text/plain"),
    )
    for name, data, canonical in specimens:
        response = await client.post(
            path,
            files={"file": (name, data, "application/octet-stream")},
            headers=owner,
        )
        assert response.status_code == 202
        document = response.json()
        assert document["status"] == "pending"
        assert document["file_size"] == len(data)
        assert document["filename"] == name
        assert document["content_type"] == canonical
        assert "object_key" not in document and "accepted_at" not in document
        assert response.headers["Location"] == f"/documents/{document['id']}"

        content_path = response.headers["Location"] + "/content"
        assert_error(await client.get(content_path), 401, "invalid_access_token")
        assert_error(await client.get(content_path, headers=other), 404, "not_found")
        download = await client.get(content_path, headers=owner)
        assert download.status_code == 200
        assert download.content == data
        assert download.headers["Content-Type"] == canonical
        assert download.headers["Cache-Control"] == "private, no-store"
        assert download.headers["Content-Disposition"].startswith("attachment; ")
        if not name.isascii():
            assert "filename*=UTF-8''%D0" in download.headers["Content-Disposition"]

    rows = await matching_rows(base)
    assert len({doc.object_key for doc in rows}) == len(specimens)
    assert all(doc.accepted_at is not None for doc in rows)
    for doc in rows:
        assert await asyncio.to_thread(anonymous_read, doc.object_key) == 403
        assert doc.object_key not in caplog.text


def multipart(filename: str, data: bytes, *, closing: bool = True) -> bytes:
    return (
        b'--BOUNDARY\r\nContent-Disposition: form-data; name="file"; filename="'
        + filename.encode()
        + b'"\r\n\r\n'
        + data
        + (b"\r\n--BOUNDARY--\r\n" if closing else b"")
    )


async def test_upload_rejects_bad_formats_and_malformed_multipart(uploads):
    client, owner, _, base, path, _ = uploads
    for name, data, mime, status, code in (
        ("sample.csv", b"sample", "text/csv", 415, "unsupported_file"),
        ("sample.txt", b"sample", "application/pdf", 415, "unsupported_file"),
        ("sample.txt", b"\xff", "text/plain", 415, "unsupported_file"),
        ("sample.txt", b"", "text/plain", 422, "validation_error"),
        (
            "sample.pdf",
            b"%PDF-1.7\ntruncated",
            "application/pdf",
            415,
            "unsupported_file",
        ),
        ("sample.pdf", pdf_bytes(pages=0), "application/pdf", 415, "unsupported_file"),
        (
            "sample.pdf",
            pdf_bytes(encrypted=True),
            "application/pdf",
            415,
            "unsupported_file",
        ),
        ("path/sample.txt", b"sample", "text/plain", 422, "validation_error"),
        ("a" * 252 + ".txt", b"sample", "text/plain", 422, "validation_error"),
    ):
        assert_error(
            await client.post(path, headers=owner, files={"file": (name, data, mime)}),
            status,
            code,
        )

    form_headers = {**owner, "Content-Type": "multipart/form-data; boundary=BOUNDARY"}
    for form in (
        multipart("sample.txt", b"sample", closing=False),
        multipart(r"C:\folder\sample.txt", b"sample"),
        multipart("control\t.txt", b"sample"),
    ):
        assert_error(
            await client.post(path, headers=form_headers, content=form),
            422,
            "validation_error",
        )
    for files in (
        [("other", ("sample.txt", b"sample"))],
        [("file", ("sample.txt", b"sample"))] * 2,
        [("file", (None, "sample"))],
    ):
        assert_error(
            await client.post(path, headers=owner, files=files),
            422,
            "validation_error",
        )
    assert await matching_rows(base) == []
    accepted = await client.post(
        path, headers=form_headers, content=multipart("sample.txt", b"sample")
    )
    assert accepted.status_code == 202


async def test_auth_and_size_gate_before_body_consumption(uploads, monkeypatch):
    from app.core.config import DEFAULT_MAX_UPLOAD_BYTES, get_settings
    from app.documents.intake import MULTIPART_OVERHEAD

    client, owner, other, base, path, _ = uploads
    settings = get_settings()
    assert settings.MAX_UPLOAD_BYTES == DEFAULT_MAX_UPLOAD_BYTES
    monkeypatch.setattr(settings, "MAX_UPLOAD_BYTES", 8)

    async def unread_body() -> AsyncIterator[bytes]:
        pytest.fail("The endpoint read a body before authorization or size gating")
        yield b""

    for headers, target, status, code in (
        ({}, path, 401, "invalid_access_token"),
        (other, path, 404, "not_found"),
        (owner, f"/knowledge-bases/{uuid4()}/documents", 404, "not_found"),
        (owner, path, 413, "file_too_large"),
    ):
        assert_error(
            await client.post(
                target,
                headers={**headers, "Content-Length": str(MULTIPART_OVERHEAD + 9)},
                content=unread_body(),
            ),
            status,
            code,
        )

    async def chunked(data: bytes) -> AsyncIterator[bytes]:
        for start in range(0, len(data), 13):
            yield data[start : start + 13]

    headers = {**owner, "Content-Type": "multipart/form-data; boundary=BOUNDARY"}
    for data in (b"123456789", b"x" * (MULTIPART_OVERHEAD + 9)):
        body = multipart("sample.txt", data)
        source = chunked(body)
        if len(data) > MULTIPART_OVERHEAD:
            # One large ASGI chunk exercises the counting guard before parser input.
            async def large_chunk(body=body) -> AsyncIterator[bytes]:
                yield body

            source = large_chunk()
        assert_error(
            await client.post(path, headers=headers, content=source),
            413,
            "file_too_large",
        )
    assert await matching_rows(base) == []
    response = await client.post(
        path, headers=headers, content=chunked(multipart("sample.TXT", b"12345678"))
    )
    assert response.status_code == 202
    monkeypatch.setattr(settings, "MAX_UPLOAD_BYTES", 9)
    response = await client.post(
        path, headers=headers, content=chunked(multipart("sample.TXT", b"123456789"))
    )
    assert response.status_code == 202


async def test_pending_consumer_observes_only_durable_acceptance(uploads, monkeypatch):
    from app.documents.pending import pending_document_ids
    from app.documents.uploads import document_session
    from app.models import DocumentModel

    client, owner, _, base, path, storage = uploads
    written = asyncio.Event()
    release = asyncio.Event()
    put = storage.put

    async def paused_put(*args):
        await put(*args)
        written.set()
        await release.wait()

    monkeypatch.setattr(storage, "put", paused_put)
    request = asyncio.create_task(
        client.post(path, headers=owner, files={"file": ("sample.txt", b"sample")})
    )
    try:
        await asyncio.wait_for(written.wait(), 10)
        (internal,) = await matching_rows(base)
        assert internal.accepted_at is None
        async with document_session() as db:
            assert internal.id not in await pending_document_ids(db)
        assert (await client.get("/documents/", headers=owner)).json() == []
        assert_error(
            await client.get(f"/documents/{internal.id}", headers=owner),
            404,
            "not_found",
        )
        assert_error(
            await client.get(f"/documents/{internal.id}/content", headers=owner),
            404,
            "not_found",
        )
    finally:
        release.set()
        response = await asyncio.wait_for(request, 10)
    assert response.status_code == 202
    assert UUID(response.json()["id"]) == internal.id
    async with document_session() as db:
        assert internal.id in await pending_document_ids(db)
        accepted = await db.get(DocumentModel, internal.id)
        assert accepted.accepted_at is not None
        accepted.status = "processing"
        await db.commit()
    async with document_session() as db:
        assert internal.id not in await pending_document_ids(db)


@pytest.mark.parametrize("committed", [False, True])
async def test_ambiguous_acceptance_commit(uploads, monkeypatch, caplog, committed):
    from app.documents.storage import StorageError
    from app.models import DocumentModel

    client, owner, _, base, path, storage = uploads
    commit = AsyncSession.commit
    attempts = 0

    async def interrupted_commit(session):
        nonlocal attempts
        accepting = any(
            isinstance(row, DocumentModel) and row.accepted_at is not None
            for row in session.dirty
        )
        if accepting:
            attempts += 1
            if committed:
                await commit(session)
            raise OperationalError("private sql", None, OSError("private diagnostic"))
        await commit(session)

    delete_object = AsyncMock(wraps=storage.delete)
    monkeypatch.setattr(storage, "delete", delete_object)
    monkeypatch.setattr(AsyncSession, "commit", interrupted_commit)
    response = await client.post(
        path, headers=owner, files={"file": ("sample.txt", b"sample")}
    )
    assert attempts == 1
    assert "private diagnostic" not in caplog.text
    if committed:
        assert response.status_code == 202
        delete_object.assert_not_awaited()
        download = await client.get(
            response.headers["Location"] + "/content", headers=owner
        )
        assert download.content == b"sample"
    else:
        assert_error(response, 503, "upload_unavailable")
        assert await matching_rows(base) == []
        delete_object.assert_awaited_once()
        key = delete_object.await_args.args[0]
        with pytest.raises(StorageError, match="Object open failed"):
            await storage.open(key)


async def test_reservation_commit_failure_never_starts_put(uploads, monkeypatch):
    from app.models import DocumentModel

    client, owner, _, base, path, storage = uploads
    commit = AsyncSession.commit

    async def lost_reservation_ack(session):
        reserving = any(isinstance(row, DocumentModel) for row in session.new)
        await commit(session)
        if reserving:
            raise OperationalError(None, None, OSError("Injected commit disconnect"))

    put = AsyncMock()
    monkeypatch.setattr(AsyncSession, "commit", lost_reservation_ack)
    monkeypatch.setattr(storage, "put", put)
    assert_error(
        await client.post(
            path, headers=owner, files={"file": ("sample.txt", b"sample")}
        ),
        503,
        "upload_unavailable",
    )
    put.assert_not_awaited()
    (internal,) = await matching_rows(base)
    assert internal.accepted_at is None


async def test_put_cleanup_retry_and_late_object_reconciliation(uploads, monkeypatch):
    from app.documents.reconcile import ABANDONED_AFTER, reconcile_uploads
    from app.documents.storage import StorageError
    from app.documents.uploads import document_session
    from app.models import DocumentModel

    client, owner, _, base, path, storage = uploads
    put = storage.put
    delete = storage.delete

    async def timed_out_put(*args):
        await put(*args)
        raise StorageError("Injected PUT timeout")

    monkeypatch.setattr(storage, "put", timed_out_put)
    monkeypatch.setattr(storage, "delete", AsyncMock(side_effect=StorageError))
    response = await client.post(
        path, headers=owner, files={"file": ("sample.txt", b"sample")}
    )
    assert_error(response, 503, "upload_unavailable")
    (internal,) = await matching_rows(base)
    assert internal.accepted_at is None
    async with document_session() as db:
        record = await db.get(DocumentModel, internal.id)
        record.created_at -= ABANDONED_AFTER + timedelta(seconds=1)
        await db.commit()

    assert await reconcile_uploads(storage) == 1
    assert len(await matching_rows(base)) == 1
    monkeypatch.setattr(storage, "delete", delete)
    assert await reconcile_uploads(storage) == 0
    assert await matching_rows(base) == []

    # S3 may finish a timed-out PUT after cleanup already removed the reservation.
    late_key = internal.object_key
    monkeypatch.setattr(storage, "put", put)
    accepted = await client.post(
        path, headers=owner, files={"file": ("live.txt", b"live")}
    )
    assert accepted.status_code == 202
    try:
        await put(late_key, BytesIO(b"late"), 4, "text/plain")
        assert await reconcile_uploads(storage) == 0
        with pytest.raises(StorageError, match="Object open failed"):
            await storage.open(late_key)
        assert await reconcile_uploads(storage) == 0
        download = await client.get(
            accepted.headers["Location"] + "/content", headers=owner
        )
        assert download.content == b"live"
    finally:
        await delete(late_key)


async def test_storage_open_failure_is_safe(uploads, monkeypatch, caplog):
    from app.documents.storage import StorageError

    client, owner, _, _, path, storage = uploads
    response = await client.post(
        path, headers=owner, files={"file": ("sample.txt", b"sample")}
    )
    assert response.status_code == 202
    monkeypatch.setattr(
        storage, "open", AsyncMock(side_effect=StorageError("private diagnostic"))
    )
    assert_error(
        await client.get(response.headers["Location"] + "/content", headers=owner),
        503,
        "file_unavailable",
    )
    assert "private diagnostic" not in caplog.text
