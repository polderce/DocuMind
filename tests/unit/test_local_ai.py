import asyncio
import json

import httpx
import pytest
from pydantic import ValidationError

from app.ai.local import LocalAIClient, LocalAIError, LocalEmbedder, LocalLLM
from app.ai.providers import EmbeddingProvider, LLMProvider
from app.core.config import Settings


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.delenv("AI_BASE_URL", raising=False)
    return Settings(DATABASE_URL="unused", _env_file=None)


@pytest.mark.asyncio
async def test_local_embedding_payloads(settings: Settings) -> None:
    vector = [1.0, *([0.0] * 1023)]
    inputs = []

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert str(request.url) == "http://127.0.0.1:1235/v1/embeddings"
        payload = json.loads(request.content)
        assert payload["model"] == "text-embedding-qwen3-embedding-0.6b"
        inputs.append(payload["input"])
        return httpx.Response(200, json={"data": [{"embedding": vector}]})

    client = LocalAIClient(settings, transport=httpx.MockTransport(handle))
    embedder: EmbeddingProvider = LocalEmbedder(client)

    assert await embedder.embed("The cabinet is blue.") == vector
    assert await embedder.embed_query("What color is the cabinet?") == vector
    assert inputs == [
        "The cabinet is blue.",
        (
            "Instruct: Given a user question, retrieve relevant passages that answer the question"
            "\nQuery: What color is the cabinet?"
        ),
    ]


@pytest.mark.asyncio
async def test_local_llm_returns_only_answer(settings: Settings) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert str(request.url) == "http://127.0.0.1:1235/v1/chat/completions"
        assert json.loads(request.content) == {
            "model": "qwen/qwen3.5-9b",
            "messages": [{"role": "user", "content": "Name a color."}],
            "max_tokens": 512,
            "stream": False,
            "reasoning_effort": "none",
            "chat_template_kwargs": {"enable_thinking": False},
        }
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": "Blue.", "reasoning_content": "Internal."}}
                ]
            },
        )

    client = LocalAIClient(settings, transport=httpx.MockTransport(handle))
    llm: LLMProvider = LocalLLM(client)

    assert await llm.generate("Name a color.") == "Blue."


@pytest.mark.asyncio
async def test_local_llm_rejects_token_limit_completion(settings: Settings) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": "Blue."}, "finish_reason": "length"}
                ]
            },
        )

    client = LocalAIClient(settings, transport=httpx.MockTransport(handle))
    with pytest.raises(LocalAIError, match="completion token limit"):
        await LocalLLM(client).generate("Name a color.")


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [200, 400])
async def test_local_llm_sends_strict_schema_without_fallback(
    settings: Settings, status: int
) -> None:
    schema = {"type": "object", "additionalProperties": False}
    payloads = []
    content = '{"status":"insufficient_evidence"}'

    def handle(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return httpx.Response(
            status, json={"choices": [{"message": {"content": content}}]}
        )

    client = LocalAIClient(settings, transport=httpx.MockTransport(handle))
    llm = LocalLLM(client, response_schema=schema)
    if status == 200:
        assert await llm.generate("Is anything known?") == content
    else:
        with pytest.raises(LocalAIError, match="request failed"):
            await llm.generate("Is anything known?")

    (payload,) = payloads
    assert payload["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "rag_response", "strict": True, "schema": schema},
    }


def test_local_configuration_rejects_external_endpoint(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert settings.AI_BASE_URL == "http://127.0.0.1:1235/v1"
    monkeypatch.setenv("AI_BASE_URL", "http://host.docker.internal:1235/v1")
    assert (
        Settings(DATABASE_URL="unused", _env_file=None).AI_BASE_URL
        == "http://host.docker.internal:1235/v1"
    )
    monkeypatch.setenv("AI_BASE_URL", "https://example.com/v1")
    with pytest.raises(ValidationError, match="AI_BASE_URL"):
        Settings(DATABASE_URL="unused", _env_file=None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "error"),
    [
        (
            httpx.Response(307, headers={"Location": "https://example.com/v1"}),
            "request failed",
        ),
        (
            httpx.Response(503, text="synthetic private input"),
            "request failed",
        ),
        (
            httpx.Response(200, json={"data": [{"embedding": [1.0]}]}),
            "invalid response",
        ),
    ],
)
async def test_local_embedding_failure_stays_local(
    settings: Settings, response: httpx.Response, error: str
) -> None:
    requests = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.host)
        return response

    client = LocalAIClient(settings, transport=httpx.MockTransport(handle))
    with pytest.raises(LocalAIError, match=error) as failure:
        await LocalEmbedder(client).embed("synthetic private input")

    assert requests == ["127.0.0.1"]
    assert "synthetic private input" not in str(failure.value)


@pytest.mark.asyncio
async def test_local_providers_share_one_in_flight_request(settings: Settings) -> None:
    active = 0

    async def handle(request: httpx.Request) -> httpx.Response:
        nonlocal active
        active += 1
        await asyncio.sleep(0)
        assert active == 1
        active -= 1
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(
                200, json={"data": [{"embedding": [1.0, *([0.0] * 1023)]}]}
            )
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "Blue."}}]}
        )

    client = LocalAIClient(settings, transport=httpx.MockTransport(handle))
    await asyncio.gather(
        LocalEmbedder(client).embed("Blue."), LocalLLM(client).generate("Blue?")
    )
