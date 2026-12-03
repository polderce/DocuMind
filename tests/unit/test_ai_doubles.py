import pytest

from app.ai.providers import EmbeddingProvider, LLMProvider
from tests.doubles import FakeEmbedder, StubLLM


@pytest.mark.asyncio
async def test_embeddings_have_fixed_dimensions_and_are_repeatable() -> None:
    embedder: EmbeddingProvider = FakeEmbedder()
    vector = await embedder.embed("Example passage")

    assert len(vector) == 4
    assert all(0 <= value <= 1 for value in vector)
    assert vector == await FakeEmbedder().embed("Example passage")
    assert vector == await embedder.embed_query("Example passage")
    assert vector != await embedder.embed("Another passage")


@pytest.mark.asyncio
async def test_llm_returns_its_configured_response() -> None:
    llm: LLMProvider = StubLLM(response="Use the supplied passage.")

    assert await llm.generate("First prompt") == "Use the supplied passage."
    assert await llm.generate("Second prompt") == "Use the supplied passage."
