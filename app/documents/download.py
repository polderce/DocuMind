import logging
from collections.abc import AsyncIterator
from urllib.parse import quote

from anyio import CancelScope
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.types import Receive, Scope, Send

from app.documents.storage import ObjectBody, StorageError
from app.models import DocumentModel

logger = logging.getLogger(__name__)


def attachment_value(filename: str, content_type: str) -> str:
    if filename.isascii():
        escaped = filename.replace('"', '\\"')
        return f'attachment; filename="{escaped}"'
    extension = "pdf" if content_type == "application/pdf" else "txt"
    encoded = quote(filename, safe="")
    return f"attachment; filename=\"document.{extension}\"; filename*=UTF-8''{encoded}"


async def close_body(body: ObjectBody, request_id: str) -> None:
    with CancelScope(shield=True):
        try:
            await run_in_threadpool(body.close)
        except StorageError:
            logger.warning("download_close_failed request_id=%s", request_id)


class DocumentDownload(StreamingResponse):
    def __init__(
        self, document: DocumentModel, body: ObjectBody, request_id: str
    ) -> None:
        self.body = body
        self.request_id = request_id
        super().__init__(
            self.chunks(),
            media_type=document.content_type,
            headers={
                "Content-Type": document.content_type,
                "Content-Length": str(document.file_size),
                "Content-Disposition": attachment_value(
                    document.filename, document.content_type
                ),
                "Cache-Control": "private, no-store",
            },
        )

    async def chunks(self) -> AsyncIterator[bytes]:
        try:
            while data := await run_in_threadpool(self.body.read, 64 * 1024):
                yield data
        except StorageError:
            # Headers are already sent; the advertised length exposes truncation.
            logger.warning("download_interrupted request_id=%s", self.request_id)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await close_body(self.body, self.request_id)
