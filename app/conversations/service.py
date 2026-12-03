import re
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.providers import EmbeddingProvider, LLMProvider
from app.conversations.models import ConversationModel, MessageModel
from app.conversations.schemas import Conversation, Message, Turn
from app.core.http import ApiError
from app.rag.prompt import QuestionBudgetExceeded
from app.rag.service import (
    Answer,
    Citation,
    InvalidRagResponse,
    RagProviderError,
    answer_question,
)
from app.retrieval.queries import require_active_scope
from app.retrieval.schemas import (
    CollectionScope,
    DocumentScope,
    KnowledgeBaseScope,
    SearchRequest,
    SearchScope,
)

HISTORY_WINDOW = 12
HISTORY_LIMIT = 3
_STOP_WORDS = frozenset(
    [
        "the",
        "and",
        "for",
        "what",
        "which",
        "when",
        "where",
        "how",
        "was",
        "were",
        "does",
        "did",
        "can",
        "you",
        "about",
        "что",
        "как",
        "где",
        "когда",
        "какой",
        "какая",
        "какие",
        "котором",
        "это",
        "про",
        "для",
        "был",
        "была",
        "были",
    ]
)
_FOLLOW_UP = frozenset(
    [
        "it",
        "its",
        "they",
        "them",
        "their",
        "that",
        "those",
        "это",
        "этот",
        "эта",
        "его",
        "её",
        "их",
        "там",
    ]
)
_citations = TypeAdapter(tuple[Citation, ...])


def conversation_view(row: ConversationModel) -> Conversation:
    scope: SearchScope
    if row.scope_type == "document":
        assert row.target_id is not None
        scope = DocumentScope(type="document", document_id=row.target_id)
    elif row.scope_type == "knowledge_base":
        assert row.target_id is not None
        scope = KnowledgeBaseScope(
            type="knowledge_base", knowledge_base_id=row.target_id
        )
    else:
        scope = CollectionScope(type="collection")
    return Conversation(id=row.id, scope=scope, created_at=row.created_at)


def owned_conversations(owner_id: UUID) -> Select[tuple[ConversationModel]]:
    return select(ConversationModel).where(ConversationModel.owner_id == owner_id)


async def require_conversation(
    db: AsyncSession, owner_id: UUID, conversation_id: UUID, *, lock: bool = False
) -> ConversationModel:
    query = owned_conversations(owner_id).where(ConversationModel.id == conversation_id)
    row = await db.scalar(query)
    if row is None:
        raise ApiError(404, "not_found", "Conversation not found")
    if lock and await db.scalar(query.with_for_update(skip_locked=True)) is None:
        raise ApiError(409, "turn_in_progress", "A question is already in progress")
    return row


async def create_conversation(
    db: AsyncSession, owner_id: UUID, scope: SearchScope
) -> Conversation:
    await require_active_scope(db, owner_id, scope)
    target_id = None
    if isinstance(scope, DocumentScope):
        target_id = scope.document_id
    elif isinstance(scope, KnowledgeBaseScope):
        target_id = scope.knowledge_base_id
    row = ConversationModel(
        owner_id=owner_id, scope_type=scope.type, target_id=target_id
    )
    db.add(row)
    await db.commit()
    return conversation_view(row)


def select_history(query: str, questions: list[str]) -> tuple[str, ...]:
    tokens = set(re.findall(r"[^\W_]+", query.casefold()))
    terms = tokens - _STOP_WORDS - _FOLLOW_UP
    ranked = []
    for question in questions:
        overlap = terms.intersection(re.findall(r"[^\W_]+", question.casefold()))
        if overlap:
            ranked.append((len(overlap), question))
    ranked.sort(key=lambda item: item[0], reverse=True)
    if not ranked and questions and tokens & _FOLLOW_UP:
        return (questions[0],)
    return tuple(question for _, question in ranked[:HISTORY_LIMIT])


async def submit_question(
    db: AsyncSession,
    owner_id: UUID,
    conversation_id: UUID,
    query: str,
    *,
    embedder: EmbeddingProvider,
    llm: LLMProvider,
) -> Turn:
    row = await require_conversation(db, owner_id, conversation_id, lock=True)
    scope = conversation_view(row).scope
    recent = (
        await db.execute(
            select(MessageModel.position, MessageModel.text)
            .where(
                MessageModel.conversation_id == row.id,
                MessageModel.role == "user",
                MessageModel.text.is_not(None),
            )
            .order_by(MessageModel.position.desc())
            .limit(HISTORY_WINDOW)
        )
    ).all()
    position = recent[0].position + 2 if recent else 1
    previous_questions = select_history(
        query, [entry.text for entry in recent if entry.text is not None]
    )

    try:
        result = await answer_question(
            db,
            owner_id,
            SearchRequest(scope=scope, query=query),
            embedder=embedder,
            llm=llm,
            previous_questions=previous_questions,
        )
        # Recheck the target even when retrieval found insufficient evidence.
        await require_active_scope(db, owner_id, scope)
    except ApiError as error:
        if error.status_code == 404:
            raise ApiError(
                409, "scope_unavailable", "Conversation scope unavailable"
            ) from None
        raise
    except QuestionBudgetExceeded:
        raise ApiError(
            422, "validation_error", "Question exceeds the prompt budget"
        ) from None
    except RagProviderError:
        raise ApiError(
            503, "rag_unavailable", "Answer generation unavailable"
        ) from None
    except InvalidRagResponse:
        raise ApiError(
            502, "invalid_rag_response", "Invalid answer from AI provider"
        ) from None

    question = MessageModel(
        conversation_id=row.id, position=position, role="user", text=query, citations=[]
    )
    answer = MessageModel(
        conversation_id=row.id,
        position=position + 1,
        role="assistant",
        status="answered" if isinstance(result, Answer) else "insufficient_evidence",
        text=result.text if isinstance(result, Answer) else None,
        citations=_citations.dump_python(result.citations, mode="json")
        if isinstance(result, Answer)
        else [],
    )
    db.add_all((question, answer))
    await db.flush()
    turn = Turn(
        question=Message.model_validate(question), answer=Message.model_validate(answer)
    )
    await db.commit()
    return turn
