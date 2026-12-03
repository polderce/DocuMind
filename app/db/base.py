from sqlalchemy.ext.asyncio import (
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import IsolatedTestSettings, get_settings
from app.core.isolation import PROBE_TIMEOUT, verify_test_isolation

settings = get_settings()
is_test = isinstance(settings, IsolatedTestSettings)
_engine = create_async_engine(
    settings.DATABASE_URL,
    echo=not is_test,
    connect_args={"timeout": PROBE_TIMEOUT} if is_test else {},
)
_session_maker = async_sessionmaker(bind=_engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


async def get_db():
    if isinstance(settings, IsolatedTestSettings):
        async with _engine.connect() as connection:
            await verify_test_isolation(connection, settings)
            await connection.rollback()
            async with _session_maker(bind=connection) as session:
                yield session
        return

    async with _session_maker() as session:
        yield session
