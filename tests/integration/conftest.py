import asyncio

import pytest
from alembic import command
from alembic.config import Config

from app.core.config import TestIsolationError
from app.core.isolation import verify_test_environment


def pytest_collection_finish(session: pytest.Session) -> None:
    if session.config.option.collectonly or session.testsfailed:
        return
    if not any(item.get_closest_marker("integration") for item in session.items):
        return

    try:
        asyncio.run(verify_test_environment())
    except TestIsolationError as error:
        pytest.exit(str(error), returncode=pytest.ExitCode.USAGE_ERROR)


@pytest.fixture(scope="session")
def migrated_database() -> None:
    # Alembic checks isolation on its own connection before applying any revision.
    command.upgrade(Config("alembic.ini"), "head")
