# ADR-005 — PostgreSQL, pgvector, and exact search

**Status** — Accepted

**Context.** Retrieval combines vector similarity with ownership, knowledge base membership, and document eligibility. Historical references must survive deletion of live artifacts.

**Decision.** Use PostgreSQL with pgvector, SQLAlchemy, and Alembic. Start with exact nearest-neighbor search over the eligible set. Consider HNSW only if benchmarks justify the cost and retrieval trade-offs. Preserve historical reference metadata independently of live artifact deletion. Derive vector dimensions and distance metric from the verified model.

**Alternatives considered.** A separate vector database, or HNSW from the initial release.

**Consequences and trade-offs.** Exact search provides a baseline for correctness and relevance. Performance depends on the number of eligible vectors and scope selectivity. Approximate indexing can change result coverage under filtering and adds tuning costs. [pgvector documentation](https://github.com/pgvector/pgvector#querying)

**Verification strategy.** Test exact ranking with controlled fixtures and all scope/ownership combinations. Verify that deletion and incomplete states exclude candidates, and that historical references persist. Benchmark representative corpus sizes and filters before an indexing decision.

**Related SRS requirements.** `FR-003`, `FR-006`–`FR-008`, `FR-013`–`FR-015`, `NFR-001`, `NFR-010`. [SRS](../requirements.md)
