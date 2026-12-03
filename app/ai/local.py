from asyncio import Lock
from functools import cache
from typing import Annotated

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.core.config import (
    MAX_EMBEDDING_CHUNK_BYTES,
    IsolatedTestSettings,
    Settings,
    get_settings,
)

EMBEDDING_MODEL = "text-embedding-qwen3-embedding-0.6b"
EMBEDDING_DIMENSIONS = 1024
QUERY_INSTRUCTION = (
    "Given a user question, retrieve relevant passages that answer the question"
)
QUERY_PREFIX = f"Instruct: {QUERY_INSTRUCTION}\nQuery: "
MAX_QUERY_BYTES = MAX_EMBEDDING_CHUNK_BYTES - len(QUERY_PREFIX.encode("utf-8"))
LLM_MODEL = "qwen/qwen3.5-9b"
LLM_CONTEXT_TOKENS = 4096
LLM_MAX_OUTPUT_TOKENS = 512


class LocalAIError(RuntimeError):
    """A local inference request failed or returned an unusable result."""


class _Embedding(BaseModel):
    embedding: Annotated[
        list[Annotated[float, Field(strict=True, allow_inf_nan=False)]],
        Field(min_length=EMBEDDING_DIMENSIONS, max_length=EMBEDDING_DIMENSIONS),
    ]


class _EmbeddingResponse(BaseModel):
    data: Annotated[list[_Embedding], Field(min_length=1, max_length=1)]


class _Message(BaseModel):
    content: str


class _Choice(BaseModel):
    message: _Message
    finish_reason: str | None = None


class _ChatResponse(BaseModel):
    choices: Annotated[list[_Choice], Field(min_length=1, max_length=1)]


class LocalAIClient:
    """Share one client across both adapters to serialize inference in a process."""

    def __init__(
        self,
        settings: Settings | IsolatedTestSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = settings.AI_BASE_URL
        self._transport = transport
        self._lock = Lock()

    async def _post[Response: BaseModel](
        self, path: str, payload: dict[str, object], response_type: type[Response]
    ) -> Response:
        try:
            async with (
                self._lock,
                httpx.AsyncClient(
                    base_url=self._base_url,
                    timeout=httpx.Timeout(120, connect=5),
                    trust_env=False,
                    follow_redirects=False,
                    transport=self._transport,
                ) as client,
            ):
                response = await client.post(path, json=payload)
                response.raise_for_status()
            return response_type.model_validate_json(response.content)
        except httpx.HTTPError:
            raise LocalAIError("Local AI request failed.") from None
        except ValidationError:
            raise LocalAIError("Local AI returned an invalid response.") from None


class LocalEmbedder:
    def __init__(self, client: LocalAIClient) -> None:
        self._client = client

    async def embed(self, text: str) -> list[float]:
        if len(text.encode("utf-8")) > MAX_EMBEDDING_CHUNK_BYTES:
            raise LocalAIError("Embedding input exceeds the context budget.")
        response = await self._client._post(
            "embeddings", {"model": EMBEDDING_MODEL, "input": text}, _EmbeddingResponse
        )
        vector = response.data[0].embedding
        if not any(vector):
            raise LocalAIError("Local AI returned a zero embedding.")
        return vector

    async def embed_query(self, text: str) -> list[float]:
        return await self.embed(QUERY_PREFIX + text)


class LocalLLM:
    def __init__(
        self, client: LocalAIClient, *, response_schema: dict[str, object] | None = None
    ) -> None:
        self._client = client
        self._response_schema = response_schema

    async def generate(self, prompt: str) -> str:
        payload: dict[str, object] = {
            "model": LLM_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": LLM_MAX_OUTPUT_TOKENS,
            "stream": False,
            "reasoning_effort": "none",
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if self._response_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "rag_response",
                    "strict": True,
                    "schema": self._response_schema,
                },
            }
        response = await self._client._post("chat/completions", payload, _ChatResponse)
        choice = response.choices[0]
        if choice.finish_reason == "length":
            raise LocalAIError("Local AI reached the completion token limit.")
        content = choice.message.content
        if not content.strip():
            raise LocalAIError("Local AI returned an empty completion.")
        return content


@cache
def local_ai_client() -> LocalAIClient:
    return LocalAIClient(get_settings())
