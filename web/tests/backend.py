"""Isolated API and worker entry points for the browser release test."""

import asyncio
import json
import os
import subprocess
import sys
from secrets import token_hex

from alembic import command
from alembic.config import Config

from app.ai.local import EMBEDDING_DIMENSIONS, LocalAIError
from app.core.isolation import verify_test_environment
from app.rag.prompt import INSTRUCTIONS
from tests.doubles import FakeEmbedder, StubLLM

embedder = FakeEmbedder(dimensions=EMBEDDING_DIMENSIONS)
RECOVERABLE_PASSAGE = "The on-call handover starts at 08:00 UTC."
answer = StubLLM(
    json.dumps(
        {
            "status": "answered",
            "answer": "The firmware deploy window starts at 09:00 UTC on Tuesdays.",
            "citations": ["S1"],
        }
    )
)


class BrowserTestLLM:
    async def generate(self, prompt: str) -> str:
        question = json.loads(prompt[len(INSTRUCTIONS) :])["question"]
        if question == "Simulate a provider outage":
            raise LocalAIError("Simulated outage")
        if question == "Is it safe to deploy on Sunday?":
            return '{"status":"insufficient_evidence"}'
        return await answer.generate(prompt)


class BrowserWorkerEmbedder:
    def __init__(self) -> None:
        self.failures_remaining = 3

    async def embed(self, text: str) -> list[float]:
        if text == RECOVERABLE_PASSAGE and self.failures_remaining:
            self.failures_remaining -= 1
            raise LocalAIError("Simulated embedding outage")
        return await embedder.embed(text)


def serve() -> None:
    import uvicorn

    from app.conversations.api import conversation_llm
    from app.main import app
    from app.retrieval.api import retrieval_embedder

    os.environ["AUTH_JWT_SECRET"] = token_hex(32)
    command.upgrade(Config("alembic.ini"), "head")
    app.dependency_overrides[retrieval_embedder] = lambda: embedder
    app.dependency_overrides[conversation_llm] = BrowserTestLLM

    with (
        subprocess.Popen(
            [sys.executable, "-m", "web.tests.backend", "worker"],
            stdout=subprocess.DEVNULL,
        ) as worker,
        subprocess.Popen([sys.executable, "-m", "app.documents.dispatch"]) as dispatch,
    ):
        try:
            uvicorn.run(app, host="127.0.0.1", port=8011, access_log=False)
        finally:
            dispatch.terminate()
            worker.terminate()


def main() -> None:
    if os.environ.get("DOCUMIND_ENV") != "test":
        raise SystemExit("Set DOCUMIND_ENV=test and configure the isolated stack.")
    asyncio.run(verify_test_environment())
    if sys.argv[1:] == ["worker"]:
        from unittest.mock import patch

        from app.documents import worker

        worker_embedder = BrowserWorkerEmbedder()
        with patch.object(worker, "worker_embedder", return_value=worker_embedder):
            worker.main()
    else:
        serve()


if __name__ == "__main__":
    main()
