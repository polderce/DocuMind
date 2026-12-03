import asyncio
import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import delete, text
from sqlalchemy.exc import DBAPIError

from app.ai.local import LocalAIError
from app.rag.prompt import INSTRUCTIONS, PROMPT_BUDGET
from tests.integration.test_auth import assert_error
from tests.integration.test_documents import create_base, document_fields
from tests.integration.test_rag import BLUE, answer_with
from tests.integration.test_rag import corpus as corpus  # noqa: PLC0414
from tests.integration.test_retrieval import QUERY_VECTOR, add_chunk

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
COLLECTION = {"type": "collection"}


@pytest.fixture
def ai(monkeypatch):
    from app.conversations.api import conversation_llm
    from app.main import app
    from app.retrieval.api import retrieval_embedder

    embed = AsyncMock(return_value=QUERY_VECTOR)
    generate = AsyncMock(return_value=answer_with("S1"))
    monkeypatch.setitem(
        app.dependency_overrides, retrieval_embedder, lambda: Mock(embed_query=embed)
    )
    monkeypatch.setitem(
        app.dependency_overrides, conversation_llm, lambda: Mock(generate=generate)
    )
    return embed, generate


async def create(client, headers, scope=COLLECTION):
    response = await client.post(
        "/conversations", headers=headers, json={"scope": scope}
    )
    assert response.status_code == 201
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json()["scope"] == scope
    return "/conversations/" + response.json()["id"]


async def ask(client, headers, path, query="What color is the cabinet?", **extra):
    return await client.post(
        path + "/questions", headers=headers, json={"query": query, **extra}
    )


async def history(client, headers, path, **params):
    response = await client.get(path + "/messages", headers=headers, params=params)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()


def last_prompt(generate):
    prompt = generate.await_args.args[0]
    assert len(prompt.encode("utf-8")) <= PROMPT_BUDGET
    return json.loads(prompt[len(INSTRUCTIONS) :])


async def seed_document(base_id, passage, *, status="completed"):
    from app.documents.uploads import document_session
    from app.models import DocumentModel

    async with document_session() as db:
        doc = DocumentModel(
            knowledge_base_id=base_id,
            status=status,
            accepted_at=datetime.now(UTC),
            **document_fields(),
        )
        db.add(doc)
        await db.flush()
        if status == "completed":
            await add_chunk(db, doc, 0, 1, passage=passage)
        await db.commit()
        return doc.id


@pytest.mark.parametrize("kind", ["document", "knowledge_base", "collection"])
async def test_fixed_scope_and_persisted_history(ownership_client, corpus, ai, kind):
    client, (owner, _) = ownership_client
    _, base, (blue, _, _) = corpus
    elsewhere = "The lamp is yellow."
    await seed_document(await create_base(client, owner), elsewhere)
    scope = {
        "document": {"type": kind, "document_id": str(blue.document_id)},
        "knowledge_base": {"type": kind, "knowledge_base_id": str(base)},
        "collection": COLLECTION,
    }[kind]
    path = await create(client, owner, scope)
    assert_error(
        await ask(client, owner, path, scope=COLLECTION), 422, "validation_error"
    )
    ai[0].assert_not_awaited()

    response = await ask(client, owner, path)
    assert response.status_code == 201
    turn = response.json()
    assert turn["question"]["role"] == "user"
    assert turn["answer"]["role"] == "assistant"
    assert turn["answer"]["status"] == "answered"
    (citation,) = turn["answer"]["citations"]
    assert citation["chunk_id"] == str(blue.id)
    assert citation["document_id"] == str(blue.document_id)
    assert citation["quote"] == BLUE
    passages = {p["text"] for p in last_prompt(ai[1])["passages"]}
    assert (
        passages
        == {
            "document": {BLUE},
            "knowledge_base": {BLUE, "The desk is green."},
            "collection": {BLUE, "The desk is green.", elsewhere},
        }[kind]
    )

    saved = await history(client, owner, path)
    assert saved["scope"] == scope
    assert saved["messages"] == [turn["question"], turn["answer"]]
    assert [message["position"] for message in saved["messages"]] == [1, 2]
    page = await history(client, owner, path, limit=1, offset=1)
    assert page["messages"] == [turn["answer"]]
    listed = (await client.get("/conversations", headers=owner)).json()
    assert listed == [{key: value for key, value in saved.items() if key != "messages"}]


async def test_owner_isolation(ownership_client, corpus, ai):
    client, (owner, other) = ownership_client
    _, own_base, (blue, _, foreign) = corpus
    for actor, scope in (
        (other, {"type": "document", "document_id": str(blue.document_id)}),
        (other, {"type": "knowledge_base", "knowledge_base_id": str(own_base)}),
        (owner, {"type": "document", "document_id": str(foreign.document_id)}),
    ):
        res = await client.post("/conversations", headers=actor, json={"scope": scope})
        assert_error(res, 404, "not_found")
    path = await create(client, owner)
    assert_error(await client.get(path + "/messages"), 401, "invalid_access_token")
    assert_error(await client.get(path + "/messages", headers=other), 404, "not_found")
    assert_error(await ask(client, other, path), 404, "not_found")
    assert (await client.get("/conversations", headers=other)).json() == []
    assert (await history(client, owner, path))["messages"] == []
    ai[0].assert_not_awaited()


@pytest.mark.parametrize("kind", ["knowledge_base", "collection"])
async def test_followup_recomputes_eligibility_and_excludes_old_quotes(
    ownership_client, corpus, ai, kind
):
    from app.documents.uploads import document_session
    from app.models import DocumentModel

    client, (owner, _) = ownership_client
    _, base, (blue, _, _) = corpus
    new_doc = await seed_document(base, "The cabinet is silver.", status="pending")
    scope = (
        {"type": "knowledge_base", "knowledge_base_id": str(base)}
        if kind == "knowledge_base"
        else COLLECTION
    )
    path = await create(client, owner, scope)
    unrelated = "When does the lunar eclipse occur?"
    other_path = await create(client, owner)
    ai[1].return_value = '{"status":"insufficient_evidence"}'
    assert (
        await ask(client, owner, other_path, "Cabinet identifier?")
    ).status_code == 201
    assert (await ask(client, owner, path, unrelated)).status_code == 201
    ai[1].return_value = answer_with("S1")
    previous = "What color is the cabinet?"
    first = await ask(client, owner, path, previous)
    assert first.status_code == 201
    assert "silver" not in str(last_prompt(ai[1])["passages"])

    assert (
        await client.delete(f"/documents/{blue.document_id}", headers=owner)
    ).status_code == 204
    async with document_session() as db:
        doc = await db.get(DocumentModel, new_doc)
        await add_chunk(db, doc, 1, 0, passage="The cabinet is silver.")
        doc.status = "completed"
        await db.commit()

    ai[1].return_value = json.dumps(
        {"status": "answered", "answer": "Silver.", "citations": ["S1"]}
    )
    response = await ask(client, owner, path, "And the cabinet finish?")
    assert response.status_code == 201
    prompt = last_prompt(ai[1])
    assert prompt["previous_questions"] == [previous]
    assert BLUE not in str(prompt)
    assert response.json()["answer"]["citations"][0]["document_id"] == str(new_doc)
    assert (await history(client, owner, path))["messages"][3] == first.json()["answer"]


@pytest.mark.parametrize("kind", ["document", "knowledge_base"])
async def test_deleted_scope_rejects_questions_and_retains_history(
    ownership_client, corpus, ai, kind
):
    client, (owner, other) = ownership_client
    _, base, (blue, _, _) = corpus
    scope = (
        {"type": kind, "document_id": str(blue.document_id)}
        if kind == "document"
        else {"type": kind, "knowledge_base_id": str(base)}
    )
    path = await create(client, owner, scope)
    assert (await ask(client, owner, path)).status_code == 201
    before = await history(client, owner, path)
    target = (
        f"/documents/{blue.document_id}"
        if kind == "document"
        else f"/knowledge-bases/{base}?confirm=true"
    )
    assert (await client.delete(target, headers=owner)).status_code == 204
    assert_error(await ask(client, owner, path), 409, "scope_unavailable")
    ai[0].assert_awaited_once()
    assert await history(client, owner, path) == before
    assert_error(await client.get(path + "/messages", headers=other), 404, "not_found")


async def test_concurrent_turn_conflicts_without_partial_history(
    ownership_client, corpus, ai
):
    client, (owner, _) = ownership_client
    path = await create(client, owner)
    started, release = asyncio.Event(), asyncio.Event()

    async def generate(prompt):
        started.set()
        await release.wait()
        return answer_with("S1")

    ai[1].side_effect = generate
    async with asyncio.TaskGroup() as group:
        first = group.create_task(ask(client, owner, path))
        try:
            await asyncio.wait_for(started.wait(), timeout=10)
            other = await asyncio.wait_for(ask(client, owner, path), timeout=5)
            assert_error(other, 409, "turn_in_progress")
            assert (await history(client, owner, path))["messages"] == []
        finally:
            release.set()
    assert first.result().status_code == 201
    ai[0].assert_awaited_once()
    assert (await ask(client, owner, path)).status_code == 201
    assert [
        m["position"] for m in (await history(client, owner, path))["messages"]
    ] == [1, 2, 3, 4]


@pytest.mark.parametrize(
    ("failure", "status", "code"),
    [
        ("embedding", 503, "rag_unavailable"),
        ("generation", 503, "rag_unavailable"),
        ("malformed", 502, "invalid_rag_response"),
        ("budget", 422, "validation_error"),
    ],
)
async def test_failed_turn_is_atomic(
    ownership_client, corpus, ai, failure, status, code
):
    client, (owner, _) = ownership_client
    path = await create(client, owner)
    if failure == "embedding":
        ai[0].side_effect = LocalAIError("private diagnostic")
    if failure == "generation":
        ai[1].side_effect = LocalAIError("private diagnostic")
    if failure == "malformed":
        ai[1].return_value = "private diagnostic"
    query = "<" * 600 if failure == "budget" else "Cabinet color?"
    response = await ask(client, owner, path, query)
    assert_error(response, status, code)
    assert "private diagnostic" not in response.text
    assert (await history(client, owner, path))["messages"] == []
    if failure == "budget":
        ai[0].assert_not_awaited()
    ai[0].side_effect = ai[1].side_effect = None
    ai[1].return_value = '{"status":"insufficient_evidence"}'
    turn = await ask(client, owner, path, "Unanswerable question?")
    assert turn.status_code == 201
    assert turn.json()["question"]["position"] == 1
    assert turn.json()["answer"]["status"] == "insufficient_evidence"
    assert turn.json()["answer"]["text"] is None
    assert "previous_questions" not in last_prompt(ai[1])


async def test_conversations_migration_is_additive_and_guards_downgrade(
    ownership_client, corpus, ai
):
    from app.conversations.models import ConversationModel
    from app.documents.uploads import document_session

    client, (owner, _) = ownership_client
    _, base, (blue, _, _) = corpus
    path = await create(client, owner)
    await ask(client, owner, path)
    before = await history(client, owner, path)
    assert len(before["messages"]) == 2

    # Keep Alembic's CLI logging config from changing the running API's loggers.
    config = Config()
    config.set_main_option("script_location", "migrations")
    previous, revision = "91dc42b7a316", "3b6c1a9e72d4"
    with pytest.raises(DBAPIError, match="Cannot remove conversations"):
        await asyncio.to_thread(command.downgrade, config, previous)
    assert await history(client, owner, path) == before
    async with document_session() as db:
        conversation_id = UUID(path.rsplit("/", 1)[1])
        await db.execute(
            delete(ConversationModel).where(ConversationModel.id == conversation_id)
        )
        await db.commit()

    try:
        await asyncio.to_thread(command.downgrade, config, previous)
        async with document_session() as db:
            assert await db.scalar(text("SELECT to_regclass('conversations')")) is None
            assert (
                await db.scalar(text("SELECT to_regclass('conversation_messages')"))
                is None
            )
    finally:
        await asyncio.to_thread(command.upgrade, config, revision)

    new_path = await create(
        client, owner, {"type": "knowledge_base", "knowledge_base_id": str(base)}
    )
    response = await ask(client, owner, new_path)
    assert response.status_code == 201
    assert response.json()["answer"]["citations"][0]["chunk_id"] == str(blue.id)
