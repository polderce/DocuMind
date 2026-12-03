# DocuMind Roadmap

The [approved SRS](requirements.md) defines product scope and acceptance criteria. The [architecture](architecture.md) and [accepted ADRs](adr/) define technical constraints. Task order follows the stated dependencies. Acceptance criteria in the tables are planned checks.

Work remains backend-first, with zero additional financial budget and no mandatory cloud deployment. Select deferred implementation details when the relevant task begins and obtain required approvals under [AGENTS.md](../AGENTS.md). Keep the existing development database intact pending approval of its migration strategy. Roadmap entries do not authorize implementation, dependencies, infrastructure changes, or scope expansion.

## v0.1.0 — Engineering Foundation

Complete the foundation before feature implementation. See [ADR-008](adr/adr-008-infrastructure-and-test-isolation.md).

| ID | Task | Depends on | Acceptance criteria |
|---|---|---|---|
| FND-001 | Repair and verify dependency configuration | — | Resolve the uv workspace mismatch so a clean checkout resolves the approved base and test toolchain. Document the lockfile workflow and verified Python/platform combinations. |
| FND-002 | Establish isolated infrastructure and fail-closed configuration | FND-001 | Verify separate development and on-demand test PostgreSQL, Redis, and object storage resources. Missing or mistaken test targets stop setup before any write, migration, task dispatch, or object operation. Preserve the existing development database. AC-009. |
| FND-003 | Establish automated backend checks | FND-002 | Document and verify a command that runs Ruff, unit tests, and an isolated API/database integration smoke test. AI mocks work independently of local or external inference. AC-009, AC-015. |
| FND-004 | Make baseline errors and diagnostics safe | FND-003 | Regression checks verify that a database failure exposes no raw exception or sensitive data. Routine logs omit sensitive SQL values and provide enough context to identify the failed request. AC-008. |
| FND-005 | Run foundation checks in CI | FND-003, FND-004 | GitHub Actions runs the agreed checks with isolated services and AI mocks within the zero-budget constraint. Required check failures fail the job. Local verification needs no hosted service. |

## v0.2.0 — Core Backend

Introduce ownership and document management through approved API contracts. See [ADR-001](adr/adr-001-module-organization.md), [ADR-002](adr/adr-002-authentication-and-authorization.md), [ADR-003](adr/adr-003-object-storage.md).

| ID | Task | Depends on | Acceptance criteria |
|---|---|---|---|
| CORE-001 | Approve initial backend contracts and ownership migration plan | FND-005 | Developer approves identity, ownership, file-access contracts, and the separate strategy for existing ownerless records. Verify any resulting migration against isolated test data before an authorized development database change. |
| CORE-002 | Implement authentication and token lifecycle | CORE-001 | Verify email/password registration, current-user lookup, Argon2id hashing, JWT expiry, and hashed refresh token rotation and revocation. Test rejected credentials and private requests. AC-001, AC-014. |
| CORE-003 | Implement knowledge base and document ownership | CORE-002 | Verify owned knowledge base creation, viewing and renaming, owned document viewing, and exactly one knowledge base per document. Cross-user list, read, and supported write operations fail. AC-002, AC-008. |
| CORE-004 | Implement private upload and durable pending handoff | CORE-003 | Approved size and format checks run before acceptance. Accepted content has a private object and durable pending record. Partial upload failures are safe. Verify the handoff with a controlled consumer before introducing the real processing worker. AC-003, AC-004. |
| CORE-005 | Implement safe individual and knowledge base deletion | CORE-004 | Non-empty base deletion requires confirmation. Successful deletion removes live records and applicable artifacts. Inject partial failures and verify a safe error or visible incomplete outcome. Affected documents remain ineligible for retrieval. Verify worker and historical-reference interactions in later releases. AC-002, AC-013, AC-016, AC-019. |

## v0.3.0 — Document Intelligence

Process files in the background and deliver scoped exact retrieval. See [ADR-004](adr/adr-004-background-processing.md), [ADR-005](adr/adr-005-database-and-vector-search.md), [ADR-006](adr/adr-006-local-first-ai.md).

| ID | Task | Depends on | Acceptance criteria |
|---|---|---|---|
| DOC-001 | Verify local AI candidates and configuration | CORE-005 | Record native and Compose connectivity, model artifact and runtime versions, embedding dimensions and distance metric, memory and context limits, and representative embedding/generation results. Verify external providers are disabled by default. Keep integration behind approved interfaces. AC-015. |
| DOC-002 | Implement reliable dispatch and worker recovery | CORE-004, CORE-005 | A Celery worker with independent database sessions consumes Redis jobs and keeps PostgreSQL authoritative for state. Verify idempotent redelivery, retry with backoff, and recovery or visible failure after dispatch or worker interruption. AC-004, AC-012. |
| DOC-003 | Extract, chunk, and embed supported documents | DOC-001, DOC-002 | Supported PDF and TXT fixtures produce source-linked chunks and embeddings in pgvector. Invalid content fails safely. Owner-requested reprocessing works. Late worker output cannot make a document affected by deletion eligible. AC-003, AC-004, AC-012, AC-019. |
| DOC-004 | Implement exact retrieval and verify eligibility | DOC-003 | Verify document, knowledge base, and collection scope with two users. Incomplete, failed, unauthorized, deleted, and deletion-affected documents supply no results. Verify file, chunk, and vector cleanup after document and base deletion. AC-005, AC-008, AC-016, AC-019. |
| DOC-005 | Publish the exact-search baseline | DOC-004 | Record a reproducible corpus, scope selectivity, query plans, and timings. Any proposal to add HNSW is backed by benchmark evidence and reviewed separately. |

## v0.4.0 — Conversational AI

Deliver the reviewed conversational backend and establish readiness for frontend work. See [ADR-006](adr/adr-006-local-first-ai.md), [ADR-007](adr/adr-007-conversational-rag.md), [ADR-008](adr/adr-008-infrastructure-and-test-isolation.md).

| ID | Task | Depends on | Acceptance criteria |
|---|---|---|---|
| RAG-001 | Build the retrieval and generation baseline | DOC-004 | The native Python pipeline validates citations against authorized retrieved passages and reports insufficient evidence without unsupported claims or fabricated references. Mocked tests run without model downloads. AC-006, AC-011, AC-015. |
| RAG-002 | Persist conversations and enforce fixed scope | RAG-001 | Verify persisted history, fixed scope, bounded use of relevant previous messages, and dynamic document eligibility across all three scopes. Deleting the selected target stops new questions and preserves authorized history. AC-006, AC-007, AC-008, AC-017. |
| RAG-003 | Preserve historical references through deletion | RAG-002 | Individual and base deletion preserve stored messages, quotations, and reference metadata. Unavailable references cannot fetch deleted content, and previous quotes cannot reintroduce deleted evidence. Verify deletion races and partial failures. AC-007, AC-013, AC-016, AC-019. |
| RAG-004 | Publish RAG evaluation and inference measurements | RAG-003, DOC-005 | A reproducible dataset and report cover relevant passages, citation validity and support, insufficient evidence, deleted sources, latency, and resource usage. Separate mocked verification from measurements on the chosen local model setup. |
| RAG-005 | Review the backend readiness gate | RAG-004 | Record approved API contracts, passing mandatory quality checks, verified data isolation, and reproducible application startup through Compose. Verify the native model path separately from mock-based CI startup. Meet all four conditions in NFR-006 before frontend implementation. AC-010. |

## v1.0.0 — Full-stack Release

Implement and verify the initial web application after the backend readiness gate.

| ID | Task | Depends on | Acceptance criteria |
|---|---|---|---|
| WEB-001 | Implement initial web workflows | RAG-005 | The interface uses approved contracts for registration and authentication, knowledge base and document management, upload and status, RAG, history, and source references with unavailable-source indicators. AC-018. |
| WEB-002 | Verify the full-stack release | WEB-001 | Verify the web workflows and ownership boundaries end to end. The documented local startup procedure, required checks, and evaluation evidence are reproducible without a paid dependency or mandatory cloud deployment. AC-008, AC-010, AC-018. See the [verification record](release-verification.md). |
