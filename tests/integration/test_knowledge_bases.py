from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from tests.integration.test_auth import assert_error

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_knowledge_base_operations(ownership_client) -> None:
    client, (owner, other) = ownership_client
    path = "/knowledge-bases"

    async def create(headers):
        response = await client.post(path, headers=headers, json={"name": "  Notes  "})
        assert response.status_code == 201
        return response.json()

    first = await create(owner)
    second = await create(owner)
    foreign = await create(other)
    assert set(first) == {"id", "name", "created_at", "updated_at", "deletion_state"}
    assert first["name"] == "Notes"
    assert first["deletion_state"] == "active"
    assert datetime.fromisoformat(first["created_at"]).utcoffset() == timedelta(0)
    assert first["id"] != second["id"]

    response = await client.get(path, headers=owner)
    assert response.status_code == 200
    assert response.json() == [second, first]
    response = await client.get(path, headers=owner, params={"limit": 1, "offset": 1})
    assert response.status_code == 200
    assert response.json() == [first]
    response = await client.get(path, headers=other)
    assert response.status_code == 200
    assert response.json() == [foreign]

    detail_path = f"{path}/{first['id']}"
    response = await client.get(detail_path, headers=owner)
    assert response.status_code == 200
    assert response.json() == first

    for target in (f"{path}/{foreign['id']}", f"{path}/{uuid4()}"):
        assert_error(await client.get(target, headers=owner), 404, "not_found")
        assert_error(
            await client.patch(target, headers=owner, json={"name": "Denied"}),
            404,
            "not_found",
        )

    response = await client.patch(
        detail_path, headers=owner, json={"name": " Revised "}
    )
    assert response.status_code == 200
    renamed = response.json()
    assert renamed == first | {"name": "Revised", "updated_at": renamed["updated_at"]}
    assert datetime.fromisoformat(renamed["updated_at"]) > datetime.fromisoformat(
        first["updated_at"]
    )
    assert (await client.get(detail_path, headers=owner)).json() == renamed


async def test_knowledge_base_authentication_and_validation(ownership_client) -> None:
    client, (owner, _) = ownership_client
    path = "/knowledge-bases"
    detail_path = f"{path}/{uuid4()}"
    for headers in ({}, {"Authorization": "Bearer invalid"}):
        for method, url, kwargs in (
            ("GET", path, {}),
            ("POST", path, {"json": {"name": "Notes"}}),
            ("GET", detail_path, {}),
            ("PATCH", detail_path, {"json": {"name": "Notes"}}),
        ):
            response = await client.request(method, url, headers=headers, **kwargs)
            assert_error(response, 401, "invalid_access_token")
            assert response.headers["WWW-Authenticate"] == "Bearer"

    for payload in (
        {},
        {"name": "  "},
        {"name": "x" * 101},
        {"name": "text\u0085"},
        {"name": "\tnotes"},
        {"name": 123},
        {"name": "Notes", "owner_id": str(uuid4())},
    ):
        for method, url in (("POST", path), ("PATCH", detail_path)):
            assert_error(
                await client.request(method, url, headers=owner, json=payload),
                422,
                "validation_error",
            )
    assert_error(
        await client.post(
            path,
            headers={**owner, "Content-Type": "application/json"},
            content=b'{"name":',
        ),
        422,
        "validation_error",
    )
    for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}):
        assert_error(
            await client.get(path, headers=owner, params=params),
            422,
            "validation_error",
        )
    assert_error(
        await client.get(f"{path}/invalid", headers=owner), 422, "validation_error"
    )
