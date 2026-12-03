from collections.abc import AsyncIterator

from asyncpg import InterfaceError as AsyncpgInterfaceError
from asyncpg import PostgresError
from sqlalchemy.exc import DBAPIError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

from app.core.config import IsolatedTestSettings, TestIsolationError, get_settings
from app.core.isolation import PROBE_TIMEOUT, verify_test_isolation

settings = get_settings()
is_test = isinstance(settings, IsolatedTestSettings)
_engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    echo_pool=False,
    hide_parameters=True,
    logging_name="documind_api",
    pool_logging_name="documind_api",
    # Tests use separate event loops and must verify each new connection.
    poolclass=NullPool if is_test else None,
    connect_args={"timeout": PROBE_TIMEOUT} if is_test else {},
)
# The engine can log SQL at INFO and the pool can log raw exceptions on cleanup.
# Use the API's safe diagnostic instead, even with verbose root logging.
_engine.sync_engine.logger.disabled = True
_engine.pool.logger.disabled = True
_session_maker = async_sessionmaker(bind=_engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


async def dispose_database_engine() -> None:
    await _engine.dispose()


class DatabaseFailure(Exception):
    def __init__(self, *, unavailable: bool) -> None:
        self.unavailable = unavailable
        super().__init__("Database operation failed")


def _is_unavailable(error: Exception) -> bool:
    if isinstance(error, (OSError, PoolTimeout, OperationalError)):
        return True
    if isinstance(error, DBAPIError) and error.connection_invalidated:
        return True

    driver_error = error.orig if isinstance(error, DBAPIError) else error
    sqlstate = getattr(driver_error, "sqlstate", None) or ""
    # PostgreSQL connection/authentication failures, server shutdown and capacity.
    return sqlstate.startswith(("08", "28")) or sqlstate in {
        "53300",
        "57P01",
        "57P02",
        "57P03",
    }


async def get_db() -> AsyncIterator[AsyncSession]:
    try:
        if isinstance(settings, IsolatedTestSettings):
            async with _engine.connect() as connection:
                await verify_test_isolation(connection, settings)
                await connection.rollback()
                async with _session_maker(bind=connection) as session:
                    yield session
            return

        async with _session_maker() as session:
            yield session
    except (
        SQLAlchemyError,
        PostgresError,
        AsyncpgInterfaceError,
        OSError,
        TestIsolationError,
    ) as error:
        raise DatabaseFailure(unavailable=_is_unavailable(error)) from None
