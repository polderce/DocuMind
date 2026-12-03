from collections.abc import Sequence
from uuid import UUID

from fastapi import APIRouter

from app.auth.api import CurrentUser
from app.core.http import RESOURCE_ERRORS, ApiRoute, DatabaseSession, Limit, Offset
from app.knowledge.models import KnowledgeBaseModel
from app.knowledge.queries import owned_bases, require_owned_base
from app.knowledge.schemas import KnowledgeBaseName, KnowledgeBaseResponse

router = APIRouter(
    prefix="/knowledge-bases",
    tags=["knowledge-bases"],
    route_class=ApiRoute,
    responses=RESOURCE_ERRORS,
)


@router.post("", status_code=201, response_model=KnowledgeBaseResponse)
async def create_knowledge_base(
    body: KnowledgeBaseName, user: CurrentUser, db: DatabaseSession
) -> KnowledgeBaseModel:
    base = KnowledgeBaseModel(owner_id=user.id, name=body.name)
    db.add(base)
    await db.commit()
    return base


@router.get("", response_model=list[KnowledgeBaseResponse])
async def list_knowledge_bases(
    user: CurrentUser, db: DatabaseSession, limit: Limit = 50, offset: Offset = 0
) -> Sequence[KnowledgeBaseModel]:
    return (
        await db.scalars(
            owned_bases(user.id)
            .order_by(
                KnowledgeBaseModel.created_at.desc(), KnowledgeBaseModel.id.desc()
            )
            .limit(limit)
            .offset(offset)
        )
    ).all()


@router.get("/{knowledge_base_id}", response_model=KnowledgeBaseResponse)
async def read_knowledge_base(
    knowledge_base_id: UUID, user: CurrentUser, db: DatabaseSession
) -> KnowledgeBaseModel:
    return await require_owned_base(db, user.id, knowledge_base_id)


@router.patch("/{knowledge_base_id}", response_model=KnowledgeBaseResponse)
async def rename_knowledge_base(
    knowledge_base_id: UUID,
    body: KnowledgeBaseName,
    user: CurrentUser,
    db: DatabaseSession,
) -> KnowledgeBaseModel:
    base = await require_owned_base(db, user.id, knowledge_base_id)
    base.name = body.name
    await db.commit()
    return base
