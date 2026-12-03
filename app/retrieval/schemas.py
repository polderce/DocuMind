from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.ai.local import MAX_QUERY_BYTES


class CollectionScope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["collection"]


class DocumentScope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["document"]
    document_id: UUID


class KnowledgeBaseScope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["knowledge_base"]
    knowledge_base_id: UUID


type SearchScope = Annotated[
    CollectionScope | DocumentScope | KnowledgeBaseScope, Field(discriminator="type")
]


class QueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Annotated[
        str,
        Field(
            min_length=1,
            max_length=MAX_QUERY_BYTES,
            description=(f"Non-blank query of at most {MAX_QUERY_BYTES} UTF-8 bytes."),
        ),
    ]

    @field_validator("query")
    @classmethod
    def validate_query(cls, query: str) -> str:
        if not query.strip() or len(query.encode("utf-8")) > MAX_QUERY_BYTES:
            raise ValueError("Query is blank or exceeds the UTF-8 byte limit")
        return query


class SearchRequest(QueryRequest):
    scope: SearchScope
    limit: Annotated[int, Field(strict=True, ge=1, le=100)] = 10


class SearchHit(BaseModel):
    chunk_id: UUID
    document_id: UUID
    knowledge_base_id: UUID
    filename: str
    text: str
    ordinal: int
    page_number: int | None
    start_offset: int
    end_offset: int
    cosine_distance: float
