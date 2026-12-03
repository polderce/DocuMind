import re
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.local import LocalAIError
from app.ai.providers import EmbeddingProvider, LLMProvider
from app.rag.prompt import assemble_prompt
from app.retrieval.queries import (
    SourceKey,
    lock_available_sources,
    nearest_chunks,
    require_active_scope,
)
from app.retrieval.schemas import SearchRequest


@dataclass(frozen=True)
class Citation:
    chunk_id: UUID
    document_id: UUID
    knowledge_base_id: UUID
    filename: str
    page_number: int | None
    start_offset: int
    end_offset: int
    quote: str

    @property
    def source_key(self) -> SourceKey:
        return self.chunk_id, self.document_id, self.knowledge_base_id


@dataclass(frozen=True)
class Answer:
    text: str
    citations: tuple[Citation, ...]


@dataclass(frozen=True)
class InsufficientEvidence:
    """No claims or citations are available for this question."""


type RagResult = Answer | InsufficientEvidence


class RagProviderError(RuntimeError):
    """An inference call failed."""

    def __init__(self, stage: Literal["embedding", "generation"]) -> None:
        self.stage = stage
        super().__init__(f"RAG {stage} unavailable.")


class InvalidRagResponse(RuntimeError):
    """The generation did not satisfy the structured response contract."""


class _GeneratedAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["answered"]
    answer: str
    citations: Annotated[list[str], Field(min_length=1)]


class _GeneratedInsufficiency(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["insufficient_evidence"]


_generation = TypeAdapter(
    Annotated[_GeneratedAnswer | _GeneratedInsufficiency, Field(discriminator="status")]
)
# Inline the same two branches for the provider's JSON grammar.
RAG_RESPONSE_SCHEMA: dict[str, object] = {
    "type": "object",
    "anyOf": [
        _GeneratedAnswer.model_json_schema(),
        _GeneratedInsufficiency.model_json_schema(),
    ],
}


async def answer_question(
    db: AsyncSession,
    owner_id: UUID,
    request: SearchRequest,
    *,
    embedder: EmbeddingProvider,
    llm: LLMProvider,
    history_terms: frozenset[str] = frozenset(),
    previous_chunk_id: UUID | None = None,
) -> RagResult:
    await require_active_scope(db, owner_id, request.scope)
    assemble_prompt(request.query, [])
    try:
        embedding = await embedder.embed_query(request.query)
    except LocalAIError:
        raise RagProviderError("embedding") from None
    hits = await nearest_chunks(db, owner_id, request.scope, embedding, request.limit)
    if history_terms or previous_chunk_id is not None:
        hits.sort(
            key=lambda hit: (
                hit.chunk_id == previous_chunk_id,
                len(
                    history_terms.intersection(
                        re.findall(r"[^\W_]+", hit.text.casefold())
                    )
                ),
            ),
            reverse=True,
        )
    prompt, evidence = assemble_prompt(
        request.query, hits, previous_chunk_id=previous_chunk_id
    )
    if not evidence:
        return InsufficientEvidence()

    try:
        completion = await llm.generate(prompt)
    except LocalAIError:
        raise RagProviderError("generation") from None
    try:
        generated = _generation.validate_json(completion, strict=True)
    except ValidationError:
        raise InvalidRagResponse("Invalid RAG response structure.") from None
    if isinstance(generated, _GeneratedInsufficiency):
        return InsufficientEvidence()

    cited_ids = set(generated.citations)
    if (
        not generated.answer.strip()
        or "\x00" in generated.answer
        or len(cited_ids) != len(generated.citations)
        or not cited_ids <= evidence.keys()
    ):
        raise InvalidRagResponse("Invalid RAG answer or citations.")

    # Uncited prompt evidence may still have influenced the answer.
    sources = {
        (hit.chunk_id, hit.document_id, hit.knowledge_base_id)
        for hit in evidence.values()
    }
    if not await lock_available_sources(db, owner_id, request.scope, sources):
        return InsufficientEvidence()

    citations = tuple(
        Citation(
            chunk_id=hit.chunk_id,
            document_id=hit.document_id,
            knowledge_base_id=hit.knowledge_base_id,
            filename=hit.filename,
            page_number=hit.page_number,
            start_offset=hit.start_offset,
            end_offset=hit.end_offset,
            quote=hit.text,
        )
        for hit in (evidence[source_id] for source_id in generated.citations)
    )
    return Answer(text=generated.answer.strip(), citations=citations)
