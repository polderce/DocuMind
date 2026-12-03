from contextlib import aclosing
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError

from tests.integration.test_auth import assert_error

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def create_base(client, headers) -> UUID:
    response = await client.post(
        "/knowledge-bases", json={"name": "Documents"}, headers=headers
    )
    assert response.status_code == 201
    return UUID(response.json()["id"])


def document_fields() -> dict[str, str | int]:
    return {
        "filename": "sample.txt",
        "object_key": f"smoke-tests/{uuid4()}.txt",
        "content_type": "text/plain",
        "file_size": 14,
    }


async def test_documents_are_visible_through_owned_knowledge_bases(
    ownership_client,
) -> None:
    from app.db.base import get_db
    from app.models import DocumentModel

    client, (owner, other) = ownership_client
    first_base = await create_base(client, owner)
    second_base = await create_base(client, owner)
    foreign_base = await create_base(client, other)

    created_at = datetime.now(UTC)
    first, second, foreign = (
        DocumentModel(
            knowledge_base_id=base,
            created_at=created_at,
            accepted_at=created_at,
            status=state,
            error_message="private processing details",
            **document_fields(),
        )
        for base, state in (
            (first_base, "pending"),
            (second_base, "failed"),
            (foreign_base, "completed"),
        )
    )
    async with aclosing(get_db()) as sessions:
        db = await anext(sessions)
        db.add_all([first, second, foreign])
        await db.commit()

    response = await client.get("/documents/", headers=owner)
    assert response.status_code == 200
    results = response.json()
    expected_ids = sorted([first.id, second.id], reverse=True)
    assert [UUID(item["id"]) for item in results] == expected_ids
    assert "private processing details" not in response.text
    for doc, error in ((first, None), (second, "Document processing failed")):
        result = next(item for item in results if item["id"] == str(doc.id))
        assert set(result) == {
            "id",
            "knowledge_base_id",
            "filename",
            "content_type",
            "file_size",
            "status",
            "error_message",
            "deletion_state",
            "created_at",
            "updated_at",
        }
        assert result["knowledge_base_id"] == str(doc.knowledge_base_id)
        assert result["status"] == doc.status
        assert result["error_message"] == error
        assert result["deletion_state"] == "active"
        detail = await client.get(f"/documents/{doc.id}", headers=owner)
        assert detail.status_code == 200
        assert detail.json() == result

    response = await client.get("/documents/", headers=other)
    assert response.status_code == 200
    assert [item["id"] for item in response.json()] == [str(foreign.id)]
    response = await client.get(
        "/documents/", headers=owner, params={"knowledge_base_id": first_base}
    )
    assert response.status_code == 200
    assert [item["id"] for item in response.json()] == [str(first.id)]
    response = await client.get(
        "/documents/", headers=owner, params={"limit": 1, "offset": 1}
    )
    assert response.status_code == 200
    assert response.json() == [results[1]]
    for missing_base in (foreign_base, uuid4()):
        assert_error(
            await client.get(
                "/documents/", headers=owner, params={"knowledge_base_id": missing_base}
            ),
            404,
            "not_found",
        )
    for missing_doc in (foreign.id, uuid4()):
        assert_error(
            await client.get(f"/documents/{missing_doc}", headers=owner),
            404,
            "not_found",
        )


async def test_document_authentication_validation_and_legacy_post(ownership_client):
    client, (owner, _) = ownership_client
    for path in ("/documents/", f"/documents/{uuid4()}"):
        for headers in ({}, {"Authorization": "Bearer invalid"}):
            response = await client.get(path, headers=headers)
            assert_error(response, 401, "invalid_access_token")
            assert response.headers["WWW-Authenticate"] == "Bearer"
    for params in (
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"knowledge_base_id": "invalid"},
    ):
        assert_error(
            await client.get("/documents/", headers=owner, params=params),
            422,
            "validation_error",
        )
    assert_error(
        await client.get("/documents/invalid", headers=owner), 422, "validation_error"
    )
    assert (
        await client.post("/documents/", headers=owner, json=document_fields())
    ).status_code == 405


async def test_ownership_foreign_keys_are_mandatory(ownership_client):
    from app.db.base import get_db
    from app.knowledge.models import KnowledgeBaseModel
    from app.models import DocumentModel

    client, (owner, _) = ownership_client
    base_id = await create_base(client, owner)

    async with aclosing(get_db()) as sessions:
        db = await anext(sessions)
        for record, sqlstate in (
            (KnowledgeBaseModel(name="Missing owner"), "23502"),
            (KnowledgeBaseModel(name="Unknown owner", owner_id=uuid4()), "23503"),
            (DocumentModel(**document_fields()), "23502"),
            (DocumentModel(knowledge_base_id=uuid4(), **document_fields()), "23503"),
        ):
            db.add(record)
            with pytest.raises(IntegrityError) as failure:
                await db.flush()
            assert failure.value.orig.sqlstate == sqlstate
            await db.rollback()

        db.add(DocumentModel(knowledge_base_id=base_id, **document_fields()))
        await db.commit()
        with pytest.raises(IntegrityError) as failure:
            await db.execute(
                delete(KnowledgeBaseModel).where(KnowledgeBaseModel.id == base_id)
            )
        assert failure.value.orig.sqlstate == "23001"
        await db.rollback()
