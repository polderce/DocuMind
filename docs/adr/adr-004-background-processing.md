# ADR-004 — Celery and Redis background processing

**Status** — Accepted

**Context.** Upload acceptance must be independent of processing completion. Dispatch failure, retries, and worker interruptions must preserve correct document state.

**Decision.** Run a dedicated Celery worker from the same codebase, use Redis as its broker, and keep PostgreSQL authoritative for state. Use independent worker database sessions, reliable dispatch, idempotent effects, and retry with backoff. Defer the exact dispatch, acknowledgement, retry, and recovery design.

**Alternatives considered.** In-process background tasks or a PostgreSQL-backed job runner.

**Consequences and trade-offs.** The worker separates processing from request lifetime. It introduces broker operation and redelivery behavior. Celery's Redis transport can redeliver unacknowledged tasks after its visibility timeout, so queue delivery cannot establish unique execution. [Celery Redis transport documentation](https://docs.celeryq.dev/en/latest/getting-started/backends-and-brokers/redis.html#visibility-timeout)

**Verification strategy.** Simulate broker outage, duplicate delivery, worker termination, and overlap with deletion. Verify recoverable or failed outcomes, safe errors, and no eligibility for incomplete work.

**Related SRS requirements.** `FR-004`–`FR-007`, `FR-012`, `NFR-002`–`NFR-005`, `NFR-010`. [SRS](../requirements.md)
