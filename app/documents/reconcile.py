"""One reconciliation pass for incomplete uploads and late S3 writes."""

import asyncio
import logging
import re
from datetime import timedelta

from sqlalchemy import select, tuple_

from app.db.base import DatabaseFailure
from app.documents.storage import ObjectStorage, StorageError, get_storage
from app.documents.uploads import OBJECT_PREFIX, cleanup_upload, document_session
from app.models import DocumentModel
from app.models.document import get_utc_now

logger = logging.getLogger(__name__)

ABANDONED_AFTER = timedelta(minutes=5)
MANAGED_KEY = re.compile(rf"{OBJECT_PREFIX}[0-9a-f]{{32}}")


async def reconcile_uploads(storage: ObjectStorage) -> int:
    cutoff = get_utc_now() - ABANDONED_AFTER
    failures = 0
    position = None
    while True:
        doc = DocumentModel
        query = (
            select(doc.created_at, doc.id, doc.knowledge_base_id)
            .where(doc.accepted_at.is_(None), doc.created_at <= cutoff)
            .order_by(doc.created_at, doc.id)
            .limit(100)
        )
        if position is not None:
            query = query.where(tuple_(doc.created_at, doc.id) > position)
        async with document_session() as db:
            rows = (await db.execute(query)).all()
        if not rows:
            break
        for created_at, document_id, base_id in rows:
            try:
                await cleanup_upload(storage, base_id, document_id)
            except DatabaseFailure, StorageError:
                failures += 1
        position = (created_at, document_id)

    cursor = None
    while True:
        keys, cursor = await storage.list_page(OBJECT_PREFIX, cursor)
        managed = [key for key in keys if MANAGED_KEY.fullmatch(key)]
        if managed:
            async with document_session() as db:
                referenced = set(
                    await db.scalars(
                        select(DocumentModel.object_key).where(
                            DocumentModel.object_key.in_(managed)
                        )
                    )
                )
            # Every key is reserved before PUT and is never reused. A listed
            # object without a reservation can only be an orphan.
            for key in managed:
                if key not in referenced:
                    try:
                        await storage.delete(key)
                    except StorageError:
                        failures += 1
        if cursor is None:
            return failures


async def main() -> int:
    try:
        failures = await reconcile_uploads(get_storage())
    except DatabaseFailure, StorageError:
        logger.error("upload_reconciliation_unavailable")
        return 1
    if failures:
        logger.error("upload_reconciliation_incomplete failures=%d", failures)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
