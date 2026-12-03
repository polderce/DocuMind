from functools import cache
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.ai.local import LocalLLM, local_ai_client
from app.ai.providers import EmbeddingProvider, LLMProvider
from app.auth.api import CurrentUser
from app.conversations.models import ConversationModel, MessageModel
from app.conversations.schemas import (
    Conversation,
    ConversationCreate,
    ConversationHistory,
    QuestionRequest,
    ReferenceResolution,
    Turn,
)
from app.conversations.service import (
    conversation_view,
    create_conversation,
    message_views,
    owned_conversations,
    require_conversation,
    resolve_reference,
    submit_question,
)
from app.core.http import (
    RESOURCE_ERRORS,
    ApiRoute,
    DatabaseSession,
    ErrorResponse,
    Limit,
    Offset,
)
from app.rag.service import RAG_RESPONSE_SCHEMA
from app.retrieval.api import retrieval_embedder

router = APIRouter(
    prefix="/conversations",
    tags=["conversations"],
    route_class=ApiRoute,
    responses=RESOURCE_ERRORS,
)


@cache
def conversation_llm() -> LLMProvider:
    return LocalLLM(local_ai_client(), response_schema=RAG_RESPONSE_SCHEMA)


@router.post("", status_code=201, responses={409: {"model": ErrorResponse}})
async def create(
    body: ConversationCreate, user: CurrentUser, db: DatabaseSession
) -> Conversation:
    return await create_conversation(db, user.id, body.scope)


@router.get("")
async def list_conversations(
    user: CurrentUser, db: DatabaseSession, limit: Limit = 50, offset: Offset = 0
) -> list[Conversation]:
    rows = await db.scalars(
        owned_conversations(user.id)
        .order_by(ConversationModel.created_at.desc(), ConversationModel.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return [conversation_view(row) for row in rows]


@router.get("/{conversation_id}/messages")
async def history(
    conversation_id: UUID,
    user: CurrentUser,
    db: DatabaseSession,
    limit: Limit = 50,
    offset: Offset = 0,
) -> ConversationHistory:
    row = await require_conversation(db, user.id, conversation_id)
    messages = await db.scalars(
        select(MessageModel)
        .where(MessageModel.conversation_id == row.id)
        .order_by(MessageModel.position)
        .limit(limit)
        .offset(offset)
    )
    conversation = conversation_view(row)
    return ConversationHistory(
        **conversation.model_dump(),
        messages=await message_views(db, user.id, conversation.scope, messages.all()),
    )


@router.get("/{conversation_id}/messages/{message_id}/citations/{chunk_id}")
async def citation_content(
    conversation_id: UUID,
    message_id: UUID,
    chunk_id: UUID,
    user: CurrentUser,
    db: DatabaseSession,
) -> ReferenceResolution:
    return await resolve_reference(db, user.id, conversation_id, message_id, chunk_id)


@router.post(
    "/{conversation_id}/questions",
    status_code=201,
    responses={409: {"model": ErrorResponse}, 502: {"model": ErrorResponse}},
)
async def ask(
    conversation_id: UUID,
    body: QuestionRequest,
    user: CurrentUser,
    db: DatabaseSession,
    embedder: Annotated[EmbeddingProvider, Depends(retrieval_embedder)],
    llm: Annotated[LLMProvider, Depends(conversation_llm)],
) -> Turn:
    return await submit_question(
        db, user.id, conversation_id, body.query, embedder=embedder, llm=llm
    )
