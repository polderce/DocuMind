from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.http import ApiError
from app.knowledge.models import KnowledgeBaseModel


def owned_bases(owner_id: UUID) -> Select[tuple[KnowledgeBaseModel]]:
    return select(KnowledgeBaseModel).where(KnowledgeBaseModel.owner_id == owner_id)


async def require_owned_base(
    db: AsyncSession,
    owner_id: UUID,
    knowledge_base_id: UUID,
    *,
    lock: bool = False,
    read_lock: bool = False,
) -> KnowledgeBaseModel:
    query = owned_bases(owner_id).where(KnowledgeBaseModel.id == knowledge_base_id)
    if lock or read_lock:
        query = query.with_for_update(read=read_lock).execution_options(
            populate_existing=True
        )
    base = await db.scalar(query)
    if base is None:
        raise ApiError(404, "not_found", "Knowledge base not found")
    return base


def require_active_base(base: KnowledgeBaseModel) -> None:
    if base.deletion_started_at is not None:
        raise ApiError(409, "deletion_in_progress", "Deletion in progress")
