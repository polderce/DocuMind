# DocuMind System Architecture

**Status** — Approved

**Requirements baseline** — Approved [Software Requirements Specification](requirements.md)

**Decision records** — [Accepted ADRs](adr/)

## 1. System context and goals

DocuMind is a backend-first, multi-user application for managing private document collections, retrieving relevant passages, and conducting conversations with verifiable source references. The project demonstrates modular backend design, asynchronous processing, local AI integration, automated verification, and reproducible evaluation on a zero-additional-budget development setup. Frontend implementation follows the backend readiness gate in `NFR-006`.

The current repository has a FastAPI metadata API, async SQLAlchemy database access, and an Alembic migration for `documents`. The current model has no ownership or knowledge base relationships. Adopt the target architecture in small changes, preserving existing contracts until the developer approves their evolution. Existing ownerless records require a separately approved migration strategy. [Current API](../app/main.py) · [Database setup](../app/db/base.py) · [Document model](../app/models/document.py) · [Initial migration](../migrations/versions/4224be1b83b1_create_documents_table.py)

## 2. High-level architecture

The FastAPI process and the Celery worker run the same application codebase. PostgreSQL owns durable product state, including processing state and vectors. Redis transports background work. Private S3-compatible storage holds uploaded files. Native macOS inference is accessed through application adapters. The eventual web client uses approved backend API contracts.

```mermaid
flowchart LR
    Client["API client / future web client"]
    subgraph App["DocuMind modular monolith"]
        API["FastAPI process"]
        Worker["Celery worker process"]
    end
    DB[("PostgreSQL + pgvector")]
    Broker[("Redis broker")]
    Store[("Private S3-compatible storage")]
    AI["Native macOS local AI runtime"]

    Client --> API
    API --> DB
    API --> Store
    API --> Broker
    Broker --> Worker
    Worker --> DB
    Worker --> Store
    Worker -->|"Embeddings"| AI
    API -->|"Query embeddings and generation"| AI
```

## 3. Module responsibilities and permitted dependencies

| Module | Responsibility | Permitted feature dependencies |
|---|---|---|
| `auth` | Registration, authentication, current-user information, credentials, and token lifecycle. | None. The application entry point supplies the authenticated identity to protected operations. |
| `knowledge` | Ownership and lifecycle of knowledge bases, including confirmation of non-empty deletion. | None for its own operations. Cross-module deletion is coordinated at the application boundary. |
| `documents` | Owned document metadata, upload and file access, processing state, and document deletion. | `knowledge` for membership and ownership checks. |
| `processing` | Background extraction, chunking, embedding generation, retries, and reporting processing outcomes. | `documents` for document state and artifact publication. |
| `retrieval` | Scoped similarity search over currently eligible documents and return of evidence with provenance. | Read interfaces from `documents` and `knowledge`. |
| `conversations` | Owned conversations, fixed scope, persistent messages, and previous-message context selection. | `documents` and `knowledge` for scope validation, `rag` for answer generation. |
| `rag` | Evidence retrieval, prompt assembly, generation, insufficient-evidence behavior, and citation validation. | `retrieval`. Receives bounded context from `conversations` as input. |

Feature modules use shared configuration, database infrastructure, and the integration interfaces they need. The application entry points wire storage, broker, embedding, and generation adapters to their consumers. Feature code accesses another module through its public operations or read interfaces. Shared code stays focused on infrastructure. Add a layer when it provides a useful boundary for a concrete feature.

## 4. Conceptual data model

| Concept | Relationship and invariant |
|---|---|
| User and refresh credential | A user has an email and password hash. Refresh credential records belong to the user and retain the hashed token and lifecycle information needed for expiry, rotation, and revocation. |
| Knowledge base and document | A knowledge base belongs to one user. Each document belongs to exactly one knowledge base with the same ownership boundary. A document has file metadata, a private object reference, and its processing outcome. |
| Chunk and embedding | A chunk belongs to a document and retains enough provenance to resolve supporting material. An embedding represents a chunk in the selected model's vector space. The physical mapping of chunks and embeddings remains open. |
| Conversation and message | A conversation belongs to one user and has a fixed scope kind and, where applicable, a selected document or knowledge base. Messages belong to the conversation and remain readable after deletion of its selected target. |
| Historical source reference | A reference belongs to a stored answer and retains enough metadata to display it and indicate availability after source deletion. It must survive removal of the live source and cannot grant access to the stored file or deleted chunks. |

This model specifies ownership and lifecycle relationships. Tables, keys, constraints, reference persistence, and migration order belong to detailed design.

## 5. Document upload and processing

1. Authenticate the requester and authorize the selected knowledge base. Enforce the configurable size limit and supported-format validation before accepting the upload. The design must specify which checks run at intake and which content failures can first be discovered during background processing.
2. Store the file privately under an application-generated unique object key. Record its metadata and `pending` state in PostgreSQL. Acceptance requires a durable path to dispatch. The dispatch design must account for both failed object/database writes and failure to publish work after a database commit.
3. The worker opens its own database session, loads the current document state, and processes eligible work. It extracts PDF or UTF-8 TXT text, creates source-linked chunks, and generates embeddings. Celery retries with backoff where the approved retry policy permits. Repeat delivery and reprocessing must not duplicate the effective artifact set.
4. Publish eligibility only after the required work succeeds and the document remains eligible to complete. Content failures produce `failed` with a safe explanation. An interruption must support recovery or become visibly failed. Intermediate artifacts can remain during incomplete work and cannot supply retrieval or RAG evidence.
5. The owner can request reprocessing for `failed` documents. A late task or stale retry cannot make a document under deletion searchable again.

```mermaid
stateDiagram-v2
    [*] --> pending: Upload accepted
    pending --> processing: Worker starts
    processing --> completed: Required work succeeds
    processing --> failed: Processing fails
    processing --> processing: Retry or recover
    pending --> failed: Dispatch cannot recover
    failed --> pending: Owner requests reprocessing
```

The four states describe processing. Deletion eligibility and incomplete deletion are separate concerns whose representation remains deferred.

## 6. Authentication and authorization

Register and authenticate using email and password, hash passwords with Argon2id, and issue expiring JWT access tokens and opaque random refresh tokens. Store only refresh-token hashes in PostgreSQL. The detailed design must define expiry, rotation, revocation, reuse handling, and how quickly revocation affects an already issued access JWT.

Derive the actor from validated authentication. Check ownership before file access, processing status, reprocessing, deletion, retrieval, conversation reads and writes, and reference resolution. Private object keys and client-supplied identifiers do not authorize access. Retrieval must apply ownership, scope, and document eligibility before selecting the nearest results. Use the same eligibility rules for direct retrieval and RAG. Keep credentials, token values, SQL parameters containing private data, and raw exception details out of diagnostics and responses.

## 7. Retrieval, conversation context, and citations

For direct retrieval, validate the requested document, knowledge base, or collection scope against the authenticated user. Embed the query and perform exact nearest-neighbor search over authorized, non-deleted `completed` documents in that scope. Exclude documents affected by ongoing or partially failed deletion. Apply ranking and result limits to that eligible set. Choose vector dimensions and distance metric after validating the embedding model and runtime.

For a conversation, check ownership and its fixed scope. Recompute document eligibility on each question. Newly completed documents can enter the scope, and deleted documents leave it. If the selected document or knowledge base has been deleted, reject new questions and retain access to history for the authorized owner.

Start with a [native Python pipeline](rag.md) that retrieves evidence and generates an answer. Add bounded, relevant history from the same authorized conversation. Stored history and evidence for a new answer serve different purposes. History remains readable, including old quotes, while new generation uses a context projection that cannot reinstate evidence from deleted or no-longer-authorized sources. Application code validates references against the authorized passages retrieved for the turn. Validation confirms provenance and authorization. Evaluation checks whether the passages actually support the answer. Where evidence is insufficient, report the limitation and omit unsupported claims and fabricated references.

## 8. Deletion, historical references, and recovery

Individual deletion removes the document, stored file, chunks, and embeddings. Confirmed deletion of a non-empty knowledge base removes the base and those artifacts for its documents. Once deletion is in effect, affected documents stay out of retrieval and RAG evidence throughout the operation and any partial failure. Report success only when required cleanup is complete. An owner must receive a safe error or be able to observe an incomplete outcome. Preserve conversation history, previously quoted text, and historical reference metadata. Mark unavailable references explicitly and prevent them from resolving deleted content.

PostgreSQL and object storage can fail independently. Deletion commits a marker before artifact cleanup and leaves it in place on partial failure so the owner can retry. Reference availability follows the same eligibility rules as retrieval, including exclusion while that marker is present. Answer generation revalidates all prompt evidence under shared base and document row locks after inference. A cited conversation turn holds these locks through commit, which orders persistence against deletion and worker mutations. Citation snapshots are stored in the message independently of live rows.

| Failure | Required architectural outcome |
|---|---|
| Object write or metadata persistence fails | A failed upload does not become an accepted, searchable document. Residual objects or records can be identified for cleanup. |
| Dispatch fails or a task is redelivered | Accepted work remains recoverable or becomes visibly failed. Redelivery has an idempotent effect. |
| Extraction, embedding, or worker execution fails | Expose a safe failure or recover. Incomplete output stays ineligible. |
| An AI runtime call fails | Distinguish an unavailable dependency from insufficient evidence. Return a safe outcome and preserve existing authorized history. The failed-turn persistence policy remains open. |
| Deletion fails partway | Preserve history and ownership boundaries, keep affected documents excluded, and surface the incomplete outcome. |

## 9. Development, deployment, and test isolation

| Mode | Application processes | Infrastructure and AI |
|---|---|---|
| Native development | FastAPI and Celery run on macOS. | Compose-managed PostgreSQL/pgvector, Redis, and object storage. Native local AI on macOS. |
| Containerized application startup | FastAPI and Celery run in Compose containers using the same codebase. | Compose runs infrastructure. The application reaches the approved native macOS AI endpoint through a verified host connection. |
| Automated testing and CI | Test runner and worker where the scenario requires one. | On-demand isolated PostgreSQL, Redis, and object storage resources. Mock embedding and generation adapters. |

Test startup must positively identify dedicated database, broker, and storage targets before any setup or writes, including migrations. Missing or unverifiable isolation stops the run, with no development fallback. Isolate queues, storage namespaces, and test credentials so a worker pointed at the wrong target cannot consume development work or affect development data. Preserve the existing development database until its migration strategy is approved.

Use uv, Ruff, pytest, pytest-asyncio, HTTPX, and GitHub Actions as planned engineering tools. Verify Compose startup through the agreed release procedure. A successful mock-based CI startup does not establish that the real macOS model path works. Docker Desktop documents a host service address for container-to-host connections. The AI listener's binding, authentication, and reachability still require an end-to-end check on the target machine. [Docker Desktop networking](https://docs.docker.com/desktop/troubleshoot-and-support/faqs/general/#how-do-i-connect-from-a-container-to-a-service-on-the-host)

## 10. Observability, evaluation, and resource limits

- Use structured local logs and correlate requests, document processing attempts, and deletion outcomes. Record safe failure categories, dispatch and queue delay, processing duration, and AI call timing. Keep source text, prompts, credentials, and signed URLs out of routine logs.
- Verify module behavior with unit tests and use real isolated infrastructure for ownership, broker redelivery, file cleanup, and deletion races. Use mocked AI for deterministic pipeline tests. Evaluate real models separately on a reproducible synthetic or approved dataset with expected relevant passages, answerable and unanswerable questions, and deleted-source cases.
- Record retrieval relevance, citation validity and support, insufficient-evidence behavior, and latency. For local inference, report model artifact and quantization, runtime version, context length, concurrency, peak memory, and throughput. For vector search, record corpus size, scope selectivity, query plans, and timings before considering HNSW. This draft sets no benchmark thresholds or results.
- The target MacBook Pro has an M3 Pro with an 11-core CPU, 14-core GPU, 18 GB unified memory, and 512 GB SSD. Measure model loading and simultaneous API, worker, and Compose use. Bound inference concurrency and context size. Reduce concurrent inference or evaluate the approved lighter model candidate if measurements warrant it. Track disk use from models, container images, files, vectors, and test data.

## 11. Deferred decisions and implementation gates

| Resolve before | Decisions and evidence needed |
|---|---|
| Changing ownership or existing contracts | Approve the ownerless-record migration, ownership and integrity rules, exposed API contracts, and token lifecycle details. |
| Implementing upload and deletion | Select and verify a free local S3 implementation and SDK, PDF parser, configurable upload limit, intake/content validation boundary, and safe dispatch, cleanup, and deletion consistency mechanisms. |
| Implementing worker and integration tests | Confirm compatible Python and dependency versions, macOS worker execution mode, acknowledgement and retry behavior, stale work recovery, and enforceable test isolation. |
| Implementing real AI and vector integration | Confirm the native inference server and versions, actual model artifacts and compatibility, embedding dimensions and metric, memory limits, and host connectivity. External data transmission requires separate approval. |
| Beginning frontend implementation | Approve contracts, pass mandatory checks, verify isolation, and demonstrate reproducible Compose startup as required by `NFR-006`. |
