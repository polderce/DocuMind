"""Use the verified model load settings with one native Bionic model at a time."""

import asyncio
import subprocess
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Response

from app.ai.local import EMBEDDING_MODEL, LLM_MODEL

BIONIC_URL = "http://127.0.0.1:1236/v1"
MODEL_SETTINGS = {
    "embeddings": (EMBEDDING_MODEL, "--context-length", "2048", "--gpu", "off"),
    "chat/completions": (LLM_MODEL, "--context-length", "4096", "--parallel", "1"),
}


async def lms(*args: str) -> None:
    await asyncio.to_thread(
        subprocess.run,
        ["lms", *args],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=60,
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.model = None
    app.state.lock = asyncio.Lock()
    async with httpx.AsyncClient(
        base_url=BIONIC_URL,
        timeout=httpx.Timeout(110, connect=5),
        trust_env=False,
        follow_redirects=False,
    ) as client:
        app.state.bionic = client
        try:
            yield
        finally:
            if app.state.model is not None:
                await lms("unload", app.state.model)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.post("/v1/{operation:path}")
async def inference(operation: str, payload: dict[str, object]) -> Response:
    if operation not in MODEL_SETTINGS:
        raise HTTPException(404)
    model, *flags = MODEL_SETTINGS[operation]
    if payload.get("model") != model:
        raise HTTPException(400, "Unsupported model.")

    async with app.state.lock:
        try:
            if app.state.model != model:
                if app.state.model is not None:
                    await lms("unload", app.state.model)
                app.state.model = None
                await lms("load", model, *flags)
                app.state.model = model
            result = await app.state.bionic.post(operation, json=payload)
            result.raise_for_status()
        except OSError, subprocess.SubprocessError, httpx.HTTPError:
            raise HTTPException(503, "Native inference is unavailable.") from None
    return Response(content=result.content, media_type="application/json")
