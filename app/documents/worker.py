"""Start the single-slot document worker on macOS or Linux."""

import asyncio
from functools import cache
from uuid import UUID

from app.ai.local import LocalAIClient, LocalEmbedder
from app.core.config import IsolatedTestSettings, TestIsolationError, get_settings
from app.core.isolation import verify_test_environment
from app.db.base import dispose_database_engine
from app.documents.broker import PROCESS_DOCUMENT, celery_app
from app.documents.processing import process_document

runner = asyncio.Runner()


@cache
def worker_embedder() -> LocalEmbedder:
    return LocalEmbedder(LocalAIClient(get_settings()))


@celery_app.task(name=PROCESS_DOCUMENT)
def consume_document(document_id: str, previous_attempts: int) -> None:
    runner.run(
        process_document(
            UUID(document_id), previous_attempts, embedder=worker_embedder()
        )
    )


def main() -> None:
    with runner:
        if isinstance(get_settings(), IsolatedTestSettings):
            try:
                runner.run(verify_test_environment())
            except TestIsolationError as error:
                raise SystemExit(str(error)) from None
        try:
            celery_app.worker_main(
                ["worker", "--pool=solo", "--concurrency=1", "--loglevel=INFO"]
            )
        finally:
            runner.run(dispose_database_engine())


if __name__ == "__main__":
    main()
