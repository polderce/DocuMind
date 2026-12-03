from collections.abc import Sequence
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request

from app.auth.api import CurrentUser
from app.core.http import (
    RESOURCE_ERRORS,
    ApiRoute,
    DatabaseSession,
    ErrorResponse,
    Limit,
    Offset,
)
from app.deletion import delete_knowledge_base
from app.knowledge.models import KnowledgeBaseModel
from app.knowledge.queries import owned_bases, require_active_base, require_owned_base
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


@router.patch(
    "/{knowledge_base_id}",
    response_model=KnowledgeBaseResponse,
    responses={409: {"model": ErrorResponse}},
)
async def rename_knowledge_base(
    knowledge_base_id: UUID,
    body: KnowledgeBaseName,
    user: CurrentUser,
    db: DatabaseSession,
) -> KnowledgeBaseModel:
    require_active_base(await require_owned_base(db, user.id, knowledge_base_id))
    base = await require_owned_base(db, user.id, knowledge_base_id, lock=True)
    require_active_base(base)
    base.name = body.name
    await db.commit()
    return base


@router.delete(
    "/{knowledge_base_id}", status_code=204, responses={409: {"model": ErrorResponse}}
)
async def remove_knowledge_base(
    knowledge_base_id: UUID,
    request: Request,
    user: CurrentUser,
    confirm: Literal["true", "false"] = "false",
) -> None:
    await delete_knowledge_base(
        user.id,
        knowledge_base_id,
        confirmed=confirm == "true",
        request_id=request.state.request_id,
    )
