from functools import cache
from typing import Annotated

from fastapi import APIRouter, Depends

from app.ai.local import LocalAIClient, LocalAIError, LocalEmbedder
from app.ai.providers import EmbeddingProvider
from app.auth.api import CurrentUser
from app.core.config import get_settings
from app.core.http import (
    RESOURCE_ERRORS,
    ApiError,
    ApiRoute,
    DatabaseSession,
    ErrorResponse,
)
from app.retrieval.queries import nearest_chunks, require_active_scope
from app.retrieval.schemas import SearchHit, SearchRequest

router = APIRouter(
    prefix="/retrieval",
    tags=["retrieval"],
    route_class=ApiRoute,
    responses=RESOURCE_ERRORS,
)


@cache
def retrieval_embedder() -> EmbeddingProvider:
    return LocalEmbedder(LocalAIClient(get_settings()))


@router.post("/search", responses={409: {"model": ErrorResponse}})
async def search(
    body: SearchRequest,
    user: CurrentUser,
    db: DatabaseSession,
    embedder: Annotated[EmbeddingProvider, Depends(retrieval_embedder)],
) -> list[SearchHit]:
    await require_active_scope(db, user.id, body.scope)
    try:
        embedding = await embedder.embed_query(body.query)
    except LocalAIError:
        raise ApiError(
            503, "embedding_unavailable", "Query embedding unavailable"
        ) from None
    return await nearest_chunks(db, user.id, body.scope, embedding, body.limit)
