import re
from datetime import datetime
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import RefreshTokenModel, UserModel
from app.auth.schemas import Credentials, TokenPair
from app.auth.security import (
    ACCESS_LIFETIME,
    REFRESH_LIFETIME,
    get_signing_key,
    hash_password,
    issue_access_token,
    utc_now,
    verify_password,
)

_REFRESH_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


async def register(db: AsyncSession, credentials: Credentials) -> UserModel | None:
    result = await db.scalars(
        insert(UserModel)
        .values(
            id=uuid4(),
            email=credentials.email,
            password_hash=await hash_password(credentials.password.get_secret_value()),
            created_at=utc_now(),
        )
        .on_conflict_do_nothing(index_elements=[UserModel.email])
        .returning(UserModel)
    )
    user = result.one_or_none()
    await db.commit()
    return user


def issue_pair(
    db: AsyncSession,
    user_id: UUID,
    now: datetime,
    expires_at: datetime,
    key: bytes,
    family_id: UUID | None = None,
) -> TokenPair:
    refresh_token = token_urlsafe(32)
    token_id = uuid4()
    db.add(
        RefreshTokenModel(
            id=token_id,
            user_id=user_id,
            family_id=family_id or token_id,
            token_hash=sha256(refresh_token.encode("ascii")).digest(),
            created_at=now,
            expires_at=expires_at,
        )
    )
    return TokenPair(
        access_token=issue_access_token(user_id, now, key),
        expires_in=int(ACCESS_LIFETIME.total_seconds()),
        refresh_token=refresh_token,
        refresh_expires_at=expires_at,
    )


async def login(db: AsyncSession, credentials: Credentials) -> TokenPair | None:
    user = await db.scalar(
        select(UserModel).where(UserModel.email == credentials.email)
    )
    if not await verify_password(
        credentials.password.get_secret_value(), user.password_hash if user else None
    ):
        return None

    assert user is not None
    key = get_signing_key()
    now = utc_now()
    pair = issue_pair(db, user.id, now, now + REFRESH_LIFETIME, key)
    await db.commit()
    return pair


async def lock_refresh_token(
    db: AsyncSession, raw_token: str
) -> RefreshTokenModel | None:
    if not _REFRESH_TOKEN.fullmatch(raw_token):
        return None
    token_hash = sha256(raw_token.encode("ascii")).digest()
    family_id = await db.scalar(
        select(RefreshTokenModel.family_id).where(
            RefreshTokenModel.token_hash == token_hash
        )
    )
    if family_id is None:
        return None

    # All mutations of a family serialize on its first token. Read the
    # presented token in a new statement after acquiring the lock.
    root_id = await db.scalar(
        select(RefreshTokenModel.id)
        .where(RefreshTokenModel.id == family_id)
        .with_for_update()
    )
    if root_id is None:
        return None
    return await db.scalar(
        select(RefreshTokenModel).where(RefreshTokenModel.token_hash == token_hash)
    )


async def revoke_family(db: AsyncSession, family_id: UUID, now: datetime) -> None:
    await db.execute(
        update(RefreshTokenModel)
        .where(
            RefreshTokenModel.family_id == family_id,
            RefreshTokenModel.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )


async def refresh(db: AsyncSession, raw_token: str) -> TokenPair | None:
    token = await lock_refresh_token(db, raw_token)
    now = utc_now()
    if token is None or token.expires_at <= now or token.revoked_at is not None:
        return None
    if token.used_at is not None:
        await revoke_family(db, token.family_id, now)
        await db.commit()
        return None

    key = get_signing_key()
    token.used_at = now
    await db.flush()  # Release the family's unique active slot before insertion.
    pair = issue_pair(db, token.user_id, now, token.expires_at, key, token.family_id)
    await db.commit()
    return pair


async def logout(db: AsyncSession, raw_token: str) -> None:
    token = await lock_refresh_token(db, raw_token)
    now = utc_now()
    if token is not None and token.expires_at > now and token.revoked_at is None:
        await revoke_family(db, token.family_id, now)
        await db.commit()
