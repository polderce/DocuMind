"""Measure the existing exact retrieval query on isolated PostgreSQL."""

import asyncio
import os
import re
from hashlib import shake_128
from math import ceil
from statistics import median
from time import perf_counter
from uuid import UUID

from sqlalchemy import event, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, create_async_engine

from app.ai.local import EMBEDDING_DIMENSIONS
from app.core.config import IsolatedTestSettings, TestIsolationError, get_settings
from app.core.isolation import PROBE_TIMEOUT, _check_postgres
from app.retrieval.schemas import CollectionScope, DocumentScope, KnowledgeBaseScope

CORPUS_SIZES = (100, 1_000, 10_000)
BASES_PER_OWNER = 5
DOCS_PER_BASE = 2
DOCS_PER_OWNER = BASES_PER_OWNER * DOCS_PER_BASE
DOCS = 2 * DOCS_PER_OWNER
LIMIT = 10
WARMUPS = 3
SAMPLES = 30
TABLES = ("knowledge_bases", "documents", "document_chunks")
CHUNK_TEXT = "Synthetic text for the DocuMind retrieval benchmark. " * 20
FIXTURE_TIME = "TIMESTAMPTZ '2026-01-01 00:00:00+00'"


def vector_bytes(key: str) -> bytes:
    return shake_128(f"doc005-v1/{key}".encode()).digest(EMBEDDING_DIMENSIONS)


async def seed_corpus(connection: AsyncConnection, size: int) -> None:
    chunks_per_doc = size // DOCS
    for table in TABLES:
        # LIKE preserves the migrated types, storage settings and indexes.
        await connection.exec_driver_sql(
            f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING ALL)"
        )
    await connection.exec_driver_sql("SET LOCAL search_path TO pg_temp, public")
    await connection.exec_driver_sql(
        f"""
        INSERT INTO pg_temp.knowledge_bases (id, owner_id, name, created_at, updated_at)
        SELECT lpad(i::text, 32, '0')::uuid,
               lpad((1 + (i - 1) / {BASES_PER_OWNER})::text, 32, '0')::uuid,
               'Synthetic base ' || i, {FIXTURE_TIME}, {FIXTURE_TIME}
        FROM generate_series(1, {2 * BASES_PER_OWNER}) AS series(i)
        """
    )
    await connection.exec_driver_sql(
        f"""
        INSERT INTO pg_temp.documents
            (id, knowledge_base_id, filename, object_key, content_type, file_size,
             status, accepted_at, created_at, updated_at)
        SELECT lpad(i::text, 32, '0')::uuid,
               lpad((1 + (i - 1) / {DOCS_PER_BASE})::text, 32, '0')::uuid,
               i || '.txt', 'synthetic/' || i, 'text/plain', $1::integer,
               'completed', {FIXTURE_TIME}, {FIXTURE_TIME}, {FIXTURE_TIME}
        FROM generate_series(1, {DOCS}) AS series(i)
        """,
        (chunks_per_doc * len(CHUNK_TEXT),),
    )
    await connection.exec_driver_sql(
        """
        INSERT INTO pg_temp.document_chunks
            (id, document_id, ordinal, start_offset, end_offset, text, embedding)
        VALUES ($1, $2, $3, $3 * char_length($4), ($3 + 1) * char_length($4),
                $4, $5::text::vector)
        """,
        [
            (
                UUID(int=index + 1),
                UUID(f"{index // chunks_per_doc + 1:032d}"),
                index % chunks_per_doc,
                CHUNK_TEXT,
                "["
                + ",".join(str(value - 128) for value in vector_bytes(str(index)))
                + "]",
            )
            for index in range(size)
        ],
    )
    for table in TABLES:
        await connection.exec_driver_sql(f"ANALYZE pg_temp.{table}")


async def measure_corpus(connection: AsyncConnection, size: int) -> None:
    from app.retrieval.queries import nearest_chunks

    scopes = (
        (DocumentScope(type="document", document_id=UUID(int=1)), 1),
        (
            KnowledgeBaseScope(type="knowledge_base", knowledge_base_id=UUID(int=1)),
            DOCS_PER_BASE,
        ),
        (CollectionScope(type="collection"), DOCS_PER_OWNER),
    )
    embedding = [float(value - 128) for value in vector_bytes("query")]
    chunks_per_doc = size // DOCS
    captured: list[tuple[str, tuple[object, ...]]] = []

    def capture(statement: str, parameters: tuple[object, ...], **_: object) -> None:
        captured.append((statement, parameters))

    async with AsyncSession(bind=connection) as db:
        for scope, scope_docs in scopes:
            event.listen(
                connection.sync_connection, "before_cursor_execute", capture, named=True
            )
            try:
                hits = await nearest_chunks(db, UUID(int=1), scope, embedding, LIMIT)
            finally:
                event.remove(
                    connection.sync_connection, "before_cursor_execute", capture
                )

            eligible = scope_docs * chunks_per_doc
            allowed = {UUID(f"{index:032d}") for index in range(1, scope_docs + 1)}
            ranking = [(hit.cosine_distance, hit.chunk_id) for hit in hits]
            if (
                len(hits) != min(LIMIT, eligible)
                or any(hit.document_id not in allowed for hit in hits)
                or ranking != sorted(ranking)
            ):
                raise RuntimeError(
                    f"Unexpected ranking or scope for {size}/{scope.type}."
                )

            for _ in range(WARMUPS - 1):
                await nearest_chunks(db, UUID(int=1), scope, embedding, LIMIT)
            times = []
            for _ in range(SAMPLES):
                started = perf_counter()
                await nearest_chunks(db, UUID(int=1), scope, embedding, LIMIT)
                times.append((perf_counter() - started) * 1_000)

            ((statement, parameters),) = captured
            captured.clear()
            plan = await connection.exec_driver_sql(
                f"EXPLAIN (ANALYZE, BUFFERS, TIMING OFF) {statement}", parameters
            )
            p95 = sorted(times)[ceil(0.95 * SAMPLES) - 1]
            print(
                f"\n{size:,} chunks | {scope.type} | {eligible:,} eligible "
                f"({eligible / size:.0%}) | client p50/p95 {median(times):.3f}/{p95:.3f} ms",
                flush=True,
            )
            for line in plan.scalars():
                print(
                    re.sub(
                        r"'\[[-\d.,eE+]+\]'::vector", "'[query vector]'::vector", line
                    )
                )


async def benchmark() -> None:
    if os.environ.get("DOCUMIND_ENV") != "test":
        raise TestIsolationError("Set DOCUMIND_ENV=test to run the benchmark.")
    settings = get_settings()
    if not isinstance(settings, IsolatedTestSettings):
        raise TestIsolationError("Set DOCUMIND_ENV=test to run the benchmark.")
    engine = create_async_engine(
        settings.DATABASE_URL,
        connect_args={"timeout": PROBE_TIMEOUT},
        hide_parameters=True,
    )
    try:
        async with engine.connect() as connection:
            await _check_postgres(connection)
            postgres = await connection.scalar(text("SHOW server_version"))
            pgvector = await connection.scalar(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            )
            if pgvector is None:
                raise TestIsolationError(
                    "The test database must have pgvector enabled."
                )
            revision = await connection.scalar(
                text("SELECT version_num FROM public.alembic_version")
            )
            settings_used = await connection.scalars(
                text(
                    "SELECT name || '=' || current_setting(name) FROM pg_settings "
                    "WHERE name IN ('jit', 'shared_buffers', 'temp_buffers', 'work_mem') "
                    "ORDER BY name"
                )
            )
            await connection.rollback()
            print(
                f"PostgreSQL {postgres} | pgvector {pgvector} | vector({EMBEDDING_DIMENSIONS})"
                f" | top-{LIMIT} | {WARMUPS} warm-ups, {SAMPLES} samples per scope",
                flush=True,
            )
            print(f"Alembic {revision} | {', '.join(settings_used)}", flush=True)
            for size in CORPUS_SIZES:
                await seed_corpus(connection, size)
                await measure_corpus(connection, size)
                # Discard this corpus and its temporary indexes before the next case.
                await connection.rollback()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(benchmark())
    except (TestIsolationError, SQLAlchemyError, OSError) as error:
        message = (
            str(error)
            if isinstance(error, TestIsolationError)
            else (
                f"Test PostgreSQL benchmark failed ({type(error).__name__}). "
                "Check database availability and the test schema migrations."
            )
        )
        raise SystemExit(message) from None
