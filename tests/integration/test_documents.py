from collections.abc import AsyncIterator
from contextlib import aclosing
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def document_payload(
    migrated_database: None,
) -> AsyncIterator[dict[str, str | int]]:
    from app.db.base import get_db
    from app.models import DocumentModel

    storage_path = f"smoke-tests/{uuid4()}.txt"
    try:
        yield {
            "filename": "smoke.txt",
            "storage_path": storage_path,
            "content_type": "text/plain",
            "file_size": 14,
        }
    finally:
        async with aclosing(get_db()) as sessions:
            session = await anext(sessions)
            await session.execute(
                delete(DocumentModel).where(DocumentModel.storage_path == storage_path)
            )
            await session.commit()


async def test_documents_api(document_payload: dict[str, str | int]) -> None:
    from app.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post("/documents/", json=document_payload)
        assert response.status_code == 201
        created = response.json()
        document_id = UUID(created["id"])
        assert {field: created[field] for field in document_payload} == document_payload
        assert created["status"] == "pending"
        assert created["error_message"] is None

        response = await client.get(f"/documents/{document_id}")
        assert response.status_code == 200
        assert response.json() == created

        response = await client.get(f"/documents/{uuid4()}")
        assert response.status_code == 404
        assert response.json() == {"detail": "Document not found"}

        response = await client.get("/documents/invalid-uuid")
        assert response.status_code == 422
        error = response.json()["detail"][0]
        assert (error["loc"], error["type"]) == (
            ["path", "document_id"],
            "uuid_parsing",
        )

        invalid_requests = (
            (document_payload | {"file_size": -1}, "file_size", "greater_than_equal"),
            (document_payload | {"status": "ready"}, "status", "extra_forbidden"),
            (
                {
                    field: value
                    for field, value in document_payload.items()
                    if field != "filename"
                },
                "filename",
                "missing",
            ),
        )
        for payload, field, error_type in invalid_requests:
            response = await client.post("/documents/", json=payload)
            assert response.status_code == 422
            error = response.json()["detail"][0]
            assert (error["loc"], error["type"]) == (["body", field], error_type)

        response = await client.get("/documents/")
        assert response.status_code == 200
        matching = [
            document
            for document in response.json()
            if document["storage_path"] == document_payload["storage_path"]
        ]
        assert matching == [created]
