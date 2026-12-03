from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator

from app.rag.service import Citation
from app.retrieval.schemas import QueryRequest, SearchScope


class ConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: SearchScope


class Conversation(BaseModel):
    id: UUID
    scope: SearchScope
    created_at: datetime


class QuestionRequest(QueryRequest):
    @field_validator("query")
    @classmethod
    def validate_storable_query(cls, query: str) -> str:
        if "\x00" in query:
            raise ValueError("Query contains a null character")
        return query


@dataclass(frozen=True)
class HistoricalCitation(Citation):
    available: bool


class ReferenceResolution(BaseModel):
    available: bool
    text: str | None


class Message(BaseModel):
    id: UUID
    position: int
    role: Literal["user", "assistant"]
    status: Literal["answered", "insufficient_evidence"] | None
    text: str | None
    citations: list[HistoricalCitation]
    created_at: datetime


class ConversationHistory(Conversation):
    messages: list[Message]


class Turn(BaseModel):
    question: Message
    answer: Message
