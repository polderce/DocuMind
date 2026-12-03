from typing import Protocol


class EmbeddingProvider(Protocol):
    async def embed(self, text: str) -> list[float]:
        """Embed a document passage."""
        ...

    async def embed_query(self, text: str) -> list[float]:
        """Embed a retrieval query in the same vector space."""
        ...


class LLMProvider(Protocol):
    async def generate(self, prompt: str) -> str: ...
