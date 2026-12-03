from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.local import LocalAIError
from app.ai.providers import EmbeddingProvider, LLMProvider
from app.rag.prompt import assemble_prompt
from app.retrieval.queries import (
    eligible_chunk_ids,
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


async def answer_question(
    db: AsyncSession,
    owner_id: UUID,
    request: SearchRequest,
    *,
    embedder: EmbeddingProvider,
    llm: LLMProvider,
    previous_questions: tuple[str, ...] = (),
) -> RagResult:
    await require_active_scope(db, owner_id, request.scope)
    assemble_prompt(request.query, [])
    try:
        embedding = await embedder.embed_query(request.query)
    except LocalAIError:
        raise RagProviderError("embedding") from None
    hits = await nearest_chunks(db, owner_id, request.scope, embedding, request.limit)
    prompt, evidence = assemble_prompt(
        request.query, hits, previous_questions=previous_questions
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
    included_ids = {hit.chunk_id for hit in evidence.values()}
    if (
        await eligible_chunk_ids(db, owner_id, request.scope, included_ids)
        != included_ids
    ):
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
