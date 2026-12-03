from dataclasses import dataclass
from hashlib import sha256


class FakeEmbedder:
    async def embed(self, text: str) -> list[float]:
        digest = sha256(text.encode("utf-8")).digest()
        return [byte / 255 for byte in digest[:4]]

    async def embed_query(self, text: str) -> list[float]:
        return await self.embed(text)


@dataclass(frozen=True)
class StubLLM:
    response: str

    async def generate(self, prompt: str) -> str:
        return self.response
