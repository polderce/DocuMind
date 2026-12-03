"""Publish due document work and recover expired attempts."""

import asyncio
import logging
import signal
from collections.abc import Callable
from uuid import UUID

from kombu.exceptions import OperationalError
from redis.exceptions import RedisError

from app.db.base import DatabaseFailure, dispose_database_engine
from app.documents.broker import PROCESS_DOCUMENT, celery_app
from app.documents.processing import due_document_ids, reserve_dispatch

logger = logging.getLogger(__name__)

POLL_SECONDS = 2
BATCH_SIZE = 100


def publish_document(document_id: UUID, previous_attempts: int) -> None:
    celery_app.send_task(PROCESS_DOCUMENT, args=(str(document_id), previous_attempts))


async def dispatch_once(
    publish: Callable[[UUID, int], None] = publish_document,
) -> None:
    for document_id in await due_document_ids(BATCH_SIZE):
        previous_attempts = await reserve_dispatch(document_id)
        if previous_attempts is None:
            continue
        try:
            await asyncio.to_thread(publish, document_id, previous_attempts)
        except OperationalError, RedisError, OSError:
            logger.warning("document_broker_unavailable")
            return


async def main() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    try:
        while not stop.is_set():
            try:
                await dispatch_once()
            except DatabaseFailure:
                logger.warning("document_dispatch_database_failure")
            try:
                await asyncio.wait_for(stop.wait(), timeout=POLL_SECONDS)
            except TimeoutError:
                pass
    finally:
        await dispose_database_engine()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
