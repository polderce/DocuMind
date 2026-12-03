# WEB-002 full-stack release verification

Verified on 2026-12-03 on macOS 27.2.1 (arm64), Docker Engine 29.9.2,
Docker Compose 5.6.1, CPython 3.14.4, and Node.js 24.15.0. Browser checks
used Playwright and Google Chrome. The acceptance baseline is the
[approved SRS](requirements.md#8-acceptance-criteria) and the
[WEB-002 roadmap entry](roadmap.md#v100--full-stack-release).

## Release checks

| Check | Result | Observed evidence |
|---|---|---|
| Browser authentication and session isolation | PASS | The deterministic browser scenario verified registration, sign-in, successful token rotation, sign-out, session loss on reload, and denial of the second user's access to private lists and deep links. Holding the second account's list responses confirmed that the previous user's data was absent from the UI. |
| Browser knowledge base and document lifecycle | PASS | The deterministic scenario verified creation, rename, empty-base and confirmed non-empty deletion, TXT/PDF upload, successful processing, authenticated download, a visible processing failure followed by a successful retry, and document deletion. |
| Browser conversations, history, citations, and error states | PASS | The deterministic scenario created conversations in all three scopes, asked questions, verified persisted history and a live citation, and opened an unavailable source with its saved quote after deletion. An AI outage left the draft recoverable and an insufficient-evidence response added no citation. |
| Production Compose startup | PASS | Built the images and started all services from a fresh project with the three documented Compose files. Alembic exited 0 at head, PostgreSQL, Redis, S3, FastAPI, and NGINX passed health checks, and `/api/` returned HTTP 200 from the only published loopback port. A browser reload on a conversation URL served the SPA and sign-in route. |
| Native Bionic browser workflow | PASS | Uploaded a synthetic TXT through NGINX. The worker and API obtained native Bionic embeddings and a Qwen3.5-9B answer containing `GLASS-82`. The test signed in after reload, reopened the persisted answer, and resolved its supporting passage. Only one model was loaded at a time through the documented local switcher. [Browser screenshot](screenshots/native-source.png) |
| Backend quality gate | PASS | `./scripts/check-backend.sh` exited 0 on fresh dedicated volumes. Ruff lint and format passed, with 24 unit and 86 integration tests passing. |
| Frontend quality gate | PASS | `npm ci`, `npm run typecheck`, `npm run lint`, `npm test` (8 tests), and `npm run build` exited 0. |
| CI configuration | PASS | `actionlint` accepted both workflows. The frontend job runs the same five npm commands. The backend job retains the canonical gate and its deterministic AI doubles. No new hosted Actions run was triggered. |
| Documentation and evaluation evidence | PASS | The README includes the stack, verified startup procedure, session lifecycle, browser screenshots, and limitations. The approved [backend readiness gate](evaluation.md#rag-005-backend-readiness-gate) and [existing RAG evaluation](evaluation.md#rag-004-conversational-rag-evaluation) remain the sources for backend readiness and model quality. |

The [mock browser check](../web/README.md#verification) uses real backend
services and deterministic AI providers. The
[Bionic check](../web/README.md#native-bionic-browser-check) uses the production
Compose stack with native inference. Bionic's automatic embedding-model load
returned HTTP 400. The verified startup uses explicit load parameters via the
[local model switcher](setup.md#interactive-bionic-runtime). WEB-002 reuses
the prior model-quality and performance results.

## Final SRS traceability

| SRS criterion | Result | Verification evidence |
|---|---|---|
| AC-001 | PASS | [Authentication integration tests](../tests/integration/test_auth.py) and the browser account-switch scenario. |
| AC-002 | PASS | [Knowledge base](../tests/integration/test_knowledge_bases.py), [document](../tests/integration/test_documents.py), and [deletion integration tests](../tests/integration/test_deletion.py), plus browser creation, rename, confirmation, and deletion. |
| AC-003 | PASS | [Upload](../tests/integration/test_uploads.py) and [processing integration tests](../tests/integration/test_processing.py) cover configurable size, validation and background rejection. The browser uploads PDF and TXT and compares the TXT download with its original bytes. |
| AC-004 | PASS | [Processing](../tests/integration/test_processing.py), [upload](../tests/integration/test_uploads.py), and [retrieval tests](../tests/integration/test_retrieval.py) cover durable acceptance, processing states, source-linked vectors, and eligibility. |
| AC-005 | PASS | [Retrieval](../tests/integration/test_retrieval.py) and [deletion tests](../tests/integration/test_deletion.py) cover owner boundaries and current eligibility in all three search scopes. |
| AC-006 | PASS | [Conversation](../tests/integration/test_conversations.py) and [RAG tests](../tests/integration/test_rag.py) exercise scope enforcement and source provenance. The browser creates all three scopes and resolves a cited passage. |
| AC-007 | PASS | [Conversation tests](../tests/integration/test_conversations.py) exercise persisted history, contextual follow-ups, and exclusion of deleted or unauthorized evidence. Both browser scenarios reopen history. |
| AC-008 | PASS | [Ownership and citation tests](../tests/integration/test_conversations.py), [deletion and mutation tests](../tests/integration/test_deletion.py), [retry isolation](../tests/integration/test_processing.py), [safe diagnostics](../tests/integration/test_database_diagnostics.py), and the browser isolation scenario. |
| AC-009 | PASS | The focused integration invocation for JWT validation exited 4 with missing test settings and exited 4 with valid settings while the test database was unavailable. Both stopped during collection. [Isolation guard tests](../tests/unit/test_isolation.py) also cover a reachable database returning the wrong identity. |
| AC-010 | PASS | [RAG-005](evaluation.md#rag-005-backend-readiness-gate) records the pre-frontend decision. The WEB-002 production Compose startup independently reproduced the application path. |
| AC-011 | PASS | [RAG abstention tests](../tests/integration/test_rag.py), the deterministic browser insufficient-evidence check, and the existing [evaluation](evaluation.md#before-and-after). |
| AC-012 | PASS | [Processing integration tests](../tests/integration/test_processing.py) cover interruption, lease recovery, retry and eligibility. The browser retry transitions from failed through accepted pending to ready. |
| AC-013 | PASS | [Conversation tests](../tests/integration/test_conversations.py) check historical references after individual deletion and when a source becomes unavailable without deletion. The browser opens the saved quote after base deletion. |
| AC-014 | PASS | [Authentication integration tests](../tests/integration/test_auth.py) verify password hashing, correct and invalid login, and safe diagnostics. |
| AC-015 | PASS | [Local AI adapter tests](../tests/unit/test_local_ai.py) enforce loopback provider configuration. Automated application checks use [deterministic doubles](../tests/doubles.py). The real browser check used local Bionic with synthetic content. |
| AC-016 | PASS | [Deletion](../tests/integration/test_deletion.py), [conversation](../tests/integration/test_conversations.py), and [retrieval tests](../tests/integration/test_retrieval.py), plus browser confirmation and preserved history after base deletion. |
| AC-017 | PASS | [Conversation tests](../tests/integration/test_conversations.py) verify dynamic eligibility and preserved history when a fixed target is removed. The browser shows the removed scope and disables new submissions. |
| AC-018 | PASS | Both [browser modes](../web/README.md#verification) exercise the initial web interface. The deterministic mode also covers unavailable-source indicators and recoverable errors. |
| AC-019 | PASS | [Deletion tests](../tests/integration/test_deletion.py) and [conversation tests](../tests/integration/test_conversations.py) exercise paused and partially failed deletion, preserved history, and isolation while artifacts remain. |

## Scope and limitations

The checked deployment is local and loopback-only. The native run establishes
the production path for one synthetic question. Model limitations documented
in the existing evaluation still apply. The test projects use separate
volumes from development, and the browser and backend gate require separate
test volumes so existing fixture history cannot block migration downgrades.

During verification, the first backend gate attempt stopped on formatting.
A subsequent attempt reused the browser fixture history and the migration
guards rejected five downgrades. The final gate passed on fresh volumes
without changing the assertions or migrations. The documented browser
procedure now uses a separate Compose project. The verification services
were stopped, and `lms ps` confirmed that the models were unloaded.

## Exploratory manual acceptance

The project owner reported the following observations from manual use of
the release baseline. They reflect the examples tried in an exploratory
session. The [RAG-004 and RAG-004.1 results](evaluation.md#rag-004-conversational-rag-evaluation)
remain the recorded RAG evaluations.

| Area | Observations |
|---|---|
| Ingestion and extraction | PDF and TXT ingestion worked. Text was extracted from Russian-language documents. |
| Language | Asking and answering in Russian worked. Translation into English worked on the example tried. System abstention messages remained in English. |
| Retrieval scope | Document-scoped retrieval returned the selected source. Single-document scope improved some answers observed during the session. |
| Insufficient evidence | The system appropriately abstained when information was missing. It also abstained on some answerable questions. Requests containing multiple questions sometimes produced abstentions. |
| Arithmetic | Some arithmetic answers were incorrect despite valid citations. |

This session was exploratory and did not use a controlled benchmark
protocol. It does not isolate the effects of model size, quantization,
available RAM, retrieval, or prompt design. Citation validation establishes
that a reference points to an eligible passage provided to the model.
Factual support and mathematical correctness still require checking the
answer against the source.
