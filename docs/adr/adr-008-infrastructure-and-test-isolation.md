# ADR-008 — Hybrid development and fail-closed test isolation

**Status** — Accepted

**Context.** Local development must be reproducible on macOS, protect existing development data, and fit available resources while supporting containerized application startup.

**Decision.** Support native macOS FastAPI and Celery development. Use Compose for infrastructure and containerized application execution, with LM Studio remaining native on macOS. Run isolated test PostgreSQL, Redis, and object storage resources on demand. Fail closed if isolation is unverified. Use mock AI in tests and CI. Plan for uv, Ruff, pytest, pytest-asyncio, HTTPX, and GitHub Actions. Preserve the existing development database until a migration strategy is approved.

**Alternatives considered.** Fully host-native setup, fully containerized inference, or reusing development services for integration tests.

**Consequences and trade-offs.** Hybrid operation uses native inference while giving the backend reproducible dependencies. Native and container modes need consistent configuration, secure host connectivity, verified target isolation, and a documented startup path.

**Verification strategy.** Verify native and Compose startup independently. Test missing and deliberately misdirected test settings and confirm failure before writes, job dispatch, or object operations. Verify that development resources remain untouched and that CI has no real AI dependency.

**Related SRS requirements.** `FR-010`, `NFR-004`, `NFR-006`, `NFR-008`, `NFR-009`. [SRS](../requirements.md)
