from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.http import ApiError
from app.knowledge.models import KnowledgeBaseModel


def owned_bases(owner_id: UUID) -> Select[tuple[KnowledgeBaseModel]]:
    return select(KnowledgeBaseModel).where(KnowledgeBaseModel.owner_id == owner_id)


async def require_owned_base(
    db: AsyncSession, owner_id: UUID, knowledge_base_id: UUID, *, lock: bool = False
) -> KnowledgeBaseModel:
    query = owned_bases(owner_id).where(KnowledgeBaseModel.id == knowledge_base_id)
    base = await db.scalar(query.with_for_update() if lock else query)
    if base is None:
        raise ApiError(404, "not_found", "Knowledge base not found")
    return base
