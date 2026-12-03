import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.ai.local import EMBEDDING_DIMENSIONS, MAX_QUERY_BYTES, LocalAIError
from app.documents.storage import StorageError
from tests.integration.test_auth import assert_error
from tests.integration.test_documents import create_base, document_fields
from tests.integration.test_processing import chunks, record, upload

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

COLLECTION = {"type": "collection"}
QUERY_VECTOR = [1.0, *([0.0] * (EMBEDDING_DIMENSIONS - 1))]


@pytest.fixture
def query_embedder(monkeypatch):
    from app.main import app
    from app.retrieval.api import retrieval_embedder

    embedder = Mock(embed_query=AsyncMock(return_value=QUERY_VECTOR))
    monkeypatch.setitem(app.dependency_overrides, retrieval_embedder, lambda: embedder)
    return embedder.embed_query


async def search(client, headers, scope, *, query="synthetic question", limit=10):
    return await client.post(
        "/retrieval/search",
        headers=headers,
        json={"scope": scope, "query": query, "limit": limit},
    )


async def add_chunk(
    db, document, first, second, *, ordinal=0, passage="Synthetic evidence"
):
    from app.models import DocumentChunkModel

    chunk = DocumentChunkModel(
        document_id=document.id,
        ordinal=ordinal,
        page_number=2,
        start_offset=3,
        end_offset=3 + len(passage),
        text=passage,
        embedding=[first, second, *([0.0] * (EMBEDDING_DIMENSIONS - 2))],
    )
    db.add(chunk)
    await db.flush()
    return chunk


async def test_exact_ranking_scope_and_eligibility(ownership_client, query_embedder):
    from app.documents.uploads import document_session
    from app.models import DocumentModel

    client, (owner, other) = ownership_client
    base = await create_base(client, owner)
    other_base = await create_base(client, owner)
    foreign_base = await create_base(client, other)
    async with document_session() as db:
        now = datetime.now(UTC)

        async def seed(base_id=base, *, state="completed", accepted=now, deleted=None):
            doc = DocumentModel(
                knowledge_base_id=base_id,
                status=state,
                accepted_at=accepted,
                deletion_started_at=deleted,
                **document_fields(),
            )
            db.add(doc)
            await db.flush()
            return doc

        document = await seed()
        far = await add_chunk(db, document, 0, 100)
        near = await add_chunk(db, document, 3, 4, ordinal=1)
        tie = await add_chunk(db, document, 3, 4, ordinal=2)
        sibling = await add_chunk(db, await seed(), 4, 3)
        elsewhere = await add_chunk(db, await seed(other_base), 1, 0)
        foreign = await seed(foreign_base)
        await add_chunk(db, foreign, 1, 0)
        pending = await seed(state="pending")
        for excluded in (
            pending,
            await seed(state="processing"),
            await seed(state="failed"),
            await seed(accepted=None),
            await seed(deleted=now),
        ):
            await add_chunk(db, excluded, 1, 0)
        await db.commit()

    doc_scope = {"type": "document", "document_id": str(document.id)}
    base_scope = {"type": "knowledge_base", "knowledge_base_id": str(base)}
    tied_ids = sorted([str(near.id), str(tie.id)])
    for scope, ids, distances in (
        (doc_scope, [*tied_ids, str(far.id)], [0.4, 0.4, 1.0]),
        (base_scope, [str(sibling.id), *tied_ids, str(far.id)], [0.2, 0.4, 0.4, 1.0]),
        (COLLECTION, [str(elsewhere.id), str(sibling.id)], [0.0, 0.2]),
    ):
        response = await search(client, owner, scope, limit=len(ids))
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        hits = response.json()
        assert [hit["chunk_id"] for hit in hits] == ids
        assert [hit["cosine_distance"] for hit in hits] == pytest.approx(distances)

    result = (await search(client, owner, doc_scope, limit=1)).json()[0]
    distance = result.pop("cosine_distance")
    assert distance == pytest.approx(0.4)
    top = min((near, tie), key=lambda chunk: chunk.id)
    assert result == {
        "chunk_id": str(top.id),
        "document_id": str(document.id),
        "knowledge_base_id": str(base),
        "filename": document.filename,
        "text": top.text,
        "ordinal": top.ordinal,
        "page_number": 2,
        "start_offset": 3,
        "end_offset": top.end_offset,
    }

    response = await search(client, owner, COLLECTION)
    assert [hit["chunk_id"] for hit in response.json()] == [
        str(elsewhere.id),
        str(sibling.id),
        *tied_ids,
        str(far.id),
    ]
    response = await search(
        client, owner, {"type": "document", "document_id": str(pending.id)}
    )
    assert response.status_code == 200 and response.json() == []
    query_embedder.reset_mock()
    for scope in (
        {"type": "document", "document_id": str(foreign.id)},
        {"type": "knowledge_base", "knowledge_base_id": str(foreign_base)},
        {"type": "document", "document_id": str(uuid4())},
    ):
        assert_error(await search(client, owner, scope), 404, "not_found")
    assert_error(await search(client, None, COLLECTION), 401, "invalid_access_token")
    query_embedder.assert_not_awaited()


async def test_validation_and_provider_failure(
    ownership_client, query_embedder, caplog
):
    client, (owner, _) = ownership_client
    for query in (
        "",
        " \t\n",
        "x" * (MAX_QUERY_BYTES + 1),
        "🙂" * (MAX_QUERY_BYTES // 4 + 1),
    ):
        assert_error(
            await search(client, owner, COLLECTION, query=query),
            422,
            "validation_error",
        )
    for limit in (0, 101, 2.5, True, "2"):
        assert_error(
            await search(client, owner, COLLECTION, limit=limit),
            422,
            "validation_error",
        )
    for scope in (
        {"type": "document"},
        {"type": "knowledge_base", "knowledge_base_id": "bad-id"},
        {"type": "collection", "document_id": str(uuid4())},
        {"type": "unknown"},
    ):
        assert_error(await search(client, owner, scope), 422, "validation_error")
    query_embedder.assert_not_awaited()

    boundary = " " + "я" * ((MAX_QUERY_BYTES - 2) // 2) + " "
    assert len(boundary.encode()) == MAX_QUERY_BYTES
    response = await client.post(
        "/retrieval/search",
        headers=owner,
        json={"scope": COLLECTION, "query": boundary},
    )
    assert response.status_code == 200 and response.json() == []
    query_embedder.assert_awaited_once_with(boundary)

    query_embedder.side_effect = LocalAIError("private provider diagnostic")
    response = await search(client, owner, COLLECTION)
    assert_error(response, 503, "embedding_unavailable")
    assert "private provider diagnostic" not in response.text + caplog.text


@pytest.mark.parametrize("delete_base", [False, True])
async def test_deletion_excludes_chunks_and_cleans_storage(
    uploads, query_embedder, monkeypatch, delete_base
):
    from app.documents.uploads import document_session
    from app.models import DocumentModel

    client, owner, _, base, _, storage = uploads
    document_id = await upload(uploads, data=b"Synthetic evidence")
    async with document_session() as db:
        document = await db.get(DocumentModel, document_id)
        document.status = "completed"
        document.processing_due_at = None
        await add_chunk(db, document, 1, 0)
        await db.commit()

    target_scope = (
        {"type": "knowledge_base", "knowledge_base_id": str(base)}
        if delete_base
        else {"type": "document", "document_id": str(document_id)}
    )
    target = (
        f"/knowledge-bases/{base}?confirm=true"
        if delete_base
        else f"/documents/{document_id}"
    )
    response = await search(client, owner, target_scope)
    assert response.status_code == 200 and len(response.json()) == 1

    started = asyncio.Event()
    resume = asyncio.Event()

    async def fail_delete(key):
        started.set()
        await resume.wait()
        raise StorageError("Synthetic storage failure")

    async def assert_excluded():
        response = await search(client, owner, COLLECTION)
        assert response.status_code == 200 and response.json() == []
        assert_error(
            await search(client, owner, target_scope), 409, "deletion_in_progress"
        )
        assert len(await chunks(document_id)) == 1
        stored = await storage.open(document.object_key)
        stored.body.close()

    with monkeypatch.context() as patch:
        patch.setattr(storage, "delete", fail_delete)
        deletion = asyncio.create_task(client.delete(target, headers=owner))
        try:
            await asyncio.wait_for(started.wait(), 10)
            await assert_excluded()
        finally:
            resume.set()
            failed = await asyncio.wait_for(deletion, 10)
    assert_error(failed, 503, "deletion_incomplete")
    await assert_excluded()

    assert (await client.delete(target, headers=owner)).status_code == 204
    assert await record(document_id) is None
    assert await chunks(document_id) == []
    with pytest.raises(StorageError):
        await storage.open(document.object_key)
    response = await search(client, owner, COLLECTION)
    assert response.status_code == 200 and response.json() == []
    assert_error(await search(client, owner, target_scope), 404, "not_found")
