# DocuMind Software Requirements Specification

**Status** — Approved

## 1. Product overview

DocuMind is an intelligent knowledge management and conversational retrieval-augmented generation (RAG) platform developed as a portfolio project using a controlled agentic engineering workflow. Backend stabilization and approval of its API contracts precede frontend implementation.

The current repository provides a document metadata API. Its document model does not yet include ownership (`app/main.py`, `app/models/document.py`, `app/schemas/document.py`). This specification describes the target release. Existing ownerless documents require a separately approved migration strategy.

The product scope is frozen. Additional features require separate developer approval.

## 2. Product objectives

| Decision | Approved objective |
|---|---|
| REQ-001 | Support semantic retrieval within an individual document and across the user's entire document collection. |
| REQ-002 | Process uploaded documents in the background. |
| REQ-003 | Support multiple users with authentication, authorization, and strict data isolation. |
| REQ-004 | Support conversational RAG with persistent history and relevant previous-message context. |
| REQ-005 | Support user-owned knowledge bases and retrieval within a selected knowledge base. |
| REQ-006 | Deliver a full-stack application with backend development as the primary priority. |

## 3. Actors and user scenarios

| Actor | Scenario |
|---|---|
| Visitor | Registers with an email address and password, then authenticates. |
| Authenticated user | Retrieves current account information, manages personal knowledge bases and documents, and views processing outcomes. |
| Document owner | Requests reprocessing after a failure or deletes an owned document. |
| Authenticated user | Searches an individual document, a selected knowledge base, or the user's entire document collection. |
| Conversation owner | Creates a conversation with a fixed retrieval scope, verifies source references, and returns to read the history or ask a follow-up question. |

Ownership is an authorization relationship. It does not introduce a separate user role.

## 4. Functional requirements

All requirements in this section are confirmed. The trace column links them to the approved product decisions and decision records. SPEC-004 identifies the final review clarifications.

| ID | Requirement | Trace |
|---|---|---|
| FR-001 | Users shall be able to register and authenticate using an email address and password. An authenticated user shall be able to retrieve their own current account information. | REQ-003, OQ-01 |
| FR-002 | The system shall authenticate and authorize private operations and enforce ownership boundaries as specified in Section 6. | REQ-003, OQ-01 |
| FR-003 | Users shall be able to create, view, rename, and delete their own knowledge bases. Deletion of a non-empty base requires explicit user confirmation. Confirmed deletion shall remove the base, its documents, stored files, chunks, and embeddings. Conversation history and historical reference metadata shall be preserved. | REQ-003, REQ-005, OQ-02, OQ-08, SPEC-004 |
| FR-004 | Users shall be able to upload PDFs with extractable text and UTF-8 TXT files. Scanned PDFs without extractable text, corrupt PDFs, and encrypted PDFs are unsupported. The system shall validate file size against a configurable maximum and validate supported format before accepting an upload. Each accepted document shall be stored under the user's ownership and belong to exactly one knowledge base. | REQ-002, REQ-003, REQ-005, OQ-02, OQ-03, OQ-10 |
| FR-005 | Accepted uploads shall be processed in the background. The owner shall be able to see the document's state (`pending`, `processing`, `completed`, or `failed`). A content failure discovered during background processing shall move the document to `failed`. A failed document shall show a safe, user-facing explanation. | REQ-002, OQ-04, OQ-10 |
| FR-006 | Processing shall extract text, split it into chunks, generate embeddings, and store vectors in PostgreSQL using pgvector. Chunks shall remain associated with their source documents. Unsupported or unsuccessfully processed documents shall be ineligible for indexing as searchable content. Incomplete or failed processing may leave intermediate artifacts, but those artifacts shall never become eligible for semantic retrieval. | REQ-001, REQ-002, REQ-005, OQ-04, OQ-10, SPEC-004 |
| FR-007 | Semantic retrieval shall support a selected document, a selected knowledge base, and the user's entire document collection. Only authorized, non-deleted `completed` documents within the requested scope may participate in retrieval or supply RAG evidence. Documents affected by an ongoing or partially failed deletion shall remain excluded from retrieval and RAG evidence. | REQ-001, REQ-002, REQ-003, REQ-005, OQ-04, OQ-09, SPEC-004 |
| FR-008 | Conversational RAG shall support all three retrieval scopes. The scope and any selected document or knowledge base shall be fixed at conversation creation. Answers supported by retrieved evidence shall include references that let the owner locate and verify the supporting material. | REQ-001, REQ-003, REQ-004, REQ-005, OQ-05, OQ-11 |
| FR-009 | The system shall persist conversations and messages and provide their history to the authorized owner in later requests. Previously stored messages and answers, including previously quoted text, shall remain accessible to that owner. The system shall use relevant previous messages from the same authorized conversation when answering follow-up questions. Previous messages shall not bypass current retrieval and authorization boundaries or reintroduce deleted sources as evidence in newly generated answers. | REQ-003, REQ-004, OQ-05, OQ-11, SPEC-004 |
| FR-010 | The initial web interface shall support registration and authentication, knowledge base management, document upload and management, document processing status, conversational RAG, conversation history, and source references with unavailable-source indicators. Frontend implementation shall begin after the backend readiness gate in NFR-006 has been met. | REQ-006, OQ-07, OQ-12 |
| FR-011 | When retrieved evidence is insufficient, the system shall communicate that limitation and avoid unsupported claims and fabricated references. | REQ-001, REQ-004, OQ-05 |
| FR-012 | An owner shall be able to request reprocessing of a `failed` document. The document shall become eligible for retrieval only after processing reaches `completed` and the eligibility conditions in FR-007 are met. | REQ-001, REQ-002, REQ-003, OQ-04, SPEC-004 |
| FR-013 | Historical messages and historical reference metadata shall be preserved after source deletion. When presenting a historical reference to an authorized owner, the system shall explicitly mark a deleted or otherwise unavailable source as unavailable. Historical references shall neither bypass authorization nor provide access to deleted document content. | REQ-003, REQ-004, OQ-05, OQ-09, SPEC-004 |
| FR-014 | Users shall be able to view and delete their own documents. Successful individual document deletion shall remove the document, its stored file, chunks, and embeddings. It shall preserve conversation history and historical reference metadata as specified in FR-013 and exclude the document from retrieval as specified in FR-007. Partial deletion failures shall be handled under NFR-010. | REQ-003, REQ-005, OQ-02, OQ-09, SPEC-004 |
| FR-015 | Retrieval in an existing conversation shall use the documents currently eligible within its fixed scope. Newly completed documents shall become eligible within the applicable scope when they meet FR-007, and deleted documents shall be excluded. If the selected document or knowledge base is deleted, the system shall reject subsequent question submissions to that conversation and keep the existing history accessible to its authorized owner. | REQ-001, REQ-003, REQ-004, REQ-005, OQ-11 |

## 5. Non-functional requirements and implementation constraints

| ID | Type | Requirement | Trace |
|---|---|---|---|
| NFR-001 | Security | User isolation shall hold for direct resource access and derived output, including retrieval inputs and results, conversation history, generated answers, and source references. | REQ-003, OQ-05, OQ-09, OQ-11 |
| NFR-002 | Processing behavior | Upload acceptance shall be independent of completion of text extraction, chunking, and embedding generation. | REQ-002, OQ-04, OQ-10 |
| NFR-003 | Error safety | Client-visible failures shall omit secrets and internal exception details. | REQ-002, REQ-003, `AGENTS.md` |
| NFR-004 | Verification constraint | Integration tests shall require an explicitly configured, isolated test database. Missing or unverified configuration shall stop the suite before any write, including fixture setup or migrations. Fallback to the development database is prohibited. | `AGENTS.md` (applies across REQ-001–REQ-006) |
| NFR-005 | Processing reliability | Interrupted processing shall support recovery or transition to a visible `failed` state. Incomplete processing shall never be reported as `completed`. | REQ-002, OQ-04 |
| NFR-006 | Release gate | Backend readiness requires approved API contracts, successful mandatory quality checks, verified user data isolation, and reproducible application startup through Docker Compose. All four conditions shall be met before frontend implementation begins. | REQ-003, REQ-006, OQ-07, OQ-12 |
| NFR-007 | Credential security | Passwords shall be stored using secure password hashing. Plaintext passwords shall not be persisted or exposed through responses or diagnostics. | REQ-003, OQ-01 |
| NFR-008 | Data-handling constraint | Transmitting user documents, extracted passages, embeddings, or conversation data to an external provider requires a separately approved data-handling decision. | REQ-003, REQ-004, OQ-06 |
| NFR-009 | Integration constraint | External embedding and LLM integrations shall be isolated behind application boundaries. Automated tests shall support mocked AI integrations. | REQ-001, REQ-002, REQ-004, OQ-06 |
| NFR-010 | Deletion reliability | Partial failures shall be handled safely for both individual document and knowledge base deletion. An incomplete deletion shall not be reported as successful. The owner shall receive a safe error or be able to observe an incomplete-deletion outcome. Failure handling shall preserve user isolation, conversation history, and historical reference metadata. Documents affected by an ongoing or partially failed deletion shall remain excluded under FR-007. | REQ-003, REQ-004, REQ-005, OQ-08, OQ-09, SPEC-004 |

PostgreSQL with pgvector is an approved storage constraint under FR-006. Docker Compose is an approved startup and release constraint under NFR-006. The modular monolith remains the target architecture under `AGENTS.md`. These constraints leave the implementation decisions in Section 10 open.

## 6. Security and data isolation

- Enforce authorization for knowledge bases, document content and metadata, processing outcomes and reprocessing, conversations, messages, and source references. User-supplied identifiers do not grant access.
- Enforce current ownership, retrieval scope, and document eligibility when selecting sources and constructing answer context. Historical messages and references do not grant access to data outside those boundaries. Deleted sources shall not be used as evidence in new answers, even if a previous message quoted them.
- Preserve the authorized owner's access to stored messages and answers, including previously quoted text, after source deletion. Historical references shall mark deleted sources as unavailable. Resolving a reference shall not expose deleted document content or disclose another user's data.
- Enforce the external data-handling approval in NFR-008 independently of provider selection.
- Obtain separate approval for a migration strategy before migrating ownerless documents to the ownership model. This specification assigns no owners to existing records.

## 7. Error handling

| Condition | Required behavior | Requirement |
|---|---|---|
| Upload exceeds the configured maximum or fails supported-format validation | Reject it before acceptance and provide a safe explanation. | FR-004, NFR-003 |
| Unsupported content or another content failure is discovered during background processing | Set the document to `failed`, show a safe explanation, and keep the document and any intermediate artifacts out of searchable content and retrieval. | FR-005, FR-006, FR-007, NFR-003 |
| Processing is interrupted | Support recovery or report a visible failure. Keep incomplete processing out of the `completed` state. | NFR-005 |
| A protected request lacks authentication or authorization | Deny the operation and withhold private data. | FR-002, NFR-001 |
| Document or knowledge base deletion is incomplete | Provide a safe error or an observable incomplete-deletion outcome. Report success only when deletion is complete. Keep affected documents out of retrieval and RAG evidence during ongoing or partially failed deletion. | FR-007, NFR-003, NFR-010 |
| A question targets a conversation whose selected document or knowledge base was deleted | Reject the submission and preserve authorized access to existing history. | FR-015 |
| Retrieved evidence is insufficient or a historic source is unavailable | Explain insufficient evidence and omit unsupported claims and fabricated references. Mark unavailable sources explicitly. | FR-011, FR-013 |

Client-visible errors shall follow NFR-003. Error codes, response schemas, and dependency failure contracts remain design decisions.

## 8. Acceptance criteria

These are specifications for future checks. Each check identifies the requirements it verifies.

| ID | Verification and expected result | Covers |
|---|---|---|
| AC-001 | Register two users with distinct emails and passwords. Authenticate each and verify that current-user information belongs to the authenticated user. Invalid credentials and unauthenticated private requests are denied. | FR-001, FR-002 |
| AC-002 | Create, view, and rename an owned knowledge base and delete an empty one. Attempt to delete a non-empty base without explicit confirmation and verify that its base and contents remain. Verify that each uploaded document belongs to exactly one owned base. View and delete an owned document. | FR-003, FR-004, FR-014 |
| AC-003 | Upload a valid text-bearing PDF and a valid UTF-8 TXT file and verify stored content is accessible to its owner. Submit an input that fails format validation and a file above the configured maximum and verify rejection before acceptance. Change the maximum and verify that it changes the acceptance outcome for an otherwise valid file. Exercise scanned, corrupt, and encrypted PDFs and invalid UTF-8 input. Verify that unsupported input never becomes eligible for indexing or retrieval, and that failures first found in background processing become `failed` with a safe explanation. | FR-004–FR-007, NFR-003 |
| AC-004 | Block a processing step and verify that upload acceptance returns before processing completes. In controlled runs, observe `pending`, `processing`, `completed`, and `failed`. After success, verify source-linked chunks and embeddings in pgvector. Exercise incomplete and failed processing with intermediate artifacts present. Verify that the artifacts remain ineligible for semantic retrieval and cannot supply RAG evidence. | FR-005–FR-007, NFR-002 |
| AC-005 | Place relevant fixtures in the selected document, elsewhere in its knowledge base, in another base owned by the same user, and in a different user's collection. Exercise direct retrieval in all three scopes. Verify that each includes relevant eligible content and excludes out-of-scope, unauthorized, non-completed, and deleted documents. | FR-007, NFR-001 |
| AC-006 | Create a conversation in each scope and verify that its retrieval respects the selected boundary. A request to change its scope or selected resource cannot alter it. For a question with known evidence, verify that the cited reference leads to supporting material. | FR-008, NFR-001 |
| AC-007 | Reopen a conversation in a later authenticated request and verify its persisted messages. Ask a follow-up that depends on a prior turn. Verify that context comes from that same conversation. Use a prior message that quoted a now-deleted source and verify that retrieval and the new answer's evidence exclude the source. Verify that prior messages cannot bypass current scope or authorization. | FR-009, FR-013, FR-015, NFR-001 |
| AC-008 | Attempt supported reads and mutations against another user's known resource identifiers, including deletion and reprocessing. Verify denial and no unauthorized mutation, and verify isolation across retrieval, conversation context, answers, and references. Trigger an internal failure and verify that the response omits raw exception details and secrets. | FR-002, FR-003, FR-007–FR-009, FR-012–FR-014, NFR-001, NFR-003 |
| AC-009 | Start the integration suite with missing and then unverified test database configuration. Both runs stop before fixture setup, migration execution, or any database write. Neither falls back to the development database. | NFR-004 |
| AC-010 | Review evidence of approved API contracts, successful mandatory checks, and verified isolation. Verify reproducible startup through Docker Compose using the agreed procedure. Confirm that all four conditions were met before frontend implementation. | FR-010, NFR-006 |
| AC-011 | Ask a question with insufficient evidence in the selected scope. The response communicates the limitation and contains no unsupported claims or fabricated references. | FR-011 |
| AC-012 | Interrupt processing before completion. Verify that it remains recoverable or becomes visibly `failed`, is never reported as `completed` while incomplete, and stays out of retrieval. As the owner, request reprocessing of a failed document and verify that a new attempt can reach `completed`. | FR-005, FR-007, FR-012, NFR-005 |
| AC-013 | Delete an individual document cited in a stored answer that contains quoted text. Verify removal of the document, its stored file, chunks, and embeddings. Reopen the conversation as its owner and verify that the historical messages and answer, including the quote, and the historical reference metadata remain. The reference is marked unavailable and cannot provide access to deleted content. Repeat the indicator check for a source that is unavailable without deletion. | FR-009, FR-013, FR-014, NFR-001 |
| AC-014 | Inspect the credential storage and authentication behavior using test credentials. Verify secure password hashing, successful authentication with the correct password, and absence of plaintext passwords in persistent storage, responses, and diagnostics. | FR-001, NFR-007 |
| AC-015 | Review the embedding and LLM integration boundaries and exercise relevant automated scenarios with mocks. Without external transmission approval, verify that user documents, extracted passages, embeddings, and conversation data are not sent to an external provider. | NFR-008, NFR-009 |
| AC-016 | Explicitly confirm deletion of a non-empty knowledge base. After successful deletion verify removal of the base, its documents, stored files, chunks, and embeddings. Verify that conversation history, previously quoted text, and historical reference metadata remain, referenced sources are marked unavailable, and the deleted documents are absent from subsequent retrieval. | FR-003, FR-007, FR-009, FR-013, FR-015 |
| AC-017 | In an existing collection-scoped or knowledge-base-scoped conversation, complete a newly eligible document and delete another. Verify that subsequent retrieval can include the newly completed document and excludes the deleted one without changing the scope. Separately delete the selected target of a document-scoped conversation and of a knowledge-base-scoped conversation. Verify that both reject subsequent question submissions and preserve authorized access to history. | FR-007–FR-009, FR-015, NFR-001 |
| AC-018 | Through the initial web interface, register and authenticate, manage an owned knowledge base, upload and manage documents, inspect processing status, ask a RAG question, reopen conversation history, view a source reference, and see an unavailable-source indicator after source deletion. | FR-010 |
| AC-019 | Exercise both individual document deletion and knowledge base deletion with a paused operation followed by a partial failure. While deletion is ongoing and after the failure, verify that affected documents are excluded from retrieval and cannot supply RAG evidence even when artifacts remain. Verify that incomplete deletion is never reported as successful and that the owner receives a safe error or can observe the incomplete outcome. Verify preservation of historical messages and reference metadata and verify user isolation. | FR-003, FR-007, FR-009, FR-013, FR-014, NFR-001, NFR-003, NFR-010 |

### Traceability and coverage assessment

| Approved product decision | Principal acceptance evidence |
|---|---|
| REQ-001 | AC-004–AC-007, AC-011, AC-012, AC-017, AC-019 |
| REQ-002 | AC-003–AC-004, AC-012, AC-018 |
| REQ-003 | AC-001, AC-008, AC-010, AC-013–AC-015, AC-019 |
| REQ-004 | AC-006–AC-008, AC-011, AC-013, AC-015–AC-019 |
| REQ-005 | AC-002, AC-005–AC-006, AC-013, AC-016–AC-019 |
| REQ-006 | AC-010, AC-018 |

All 15 functional requirements and 10 non-functional requirements have a source and at least one linked acceptance criterion. AC-009 covers the repository-wide test database safety rule. The ownerless-data migration remains a separate approval gate. The coverage assessment is documentary and records no executed tests.

## 9. Scope and exclusions

**In scope** — Email/password registration and authentication, current-user information, owned knowledge bases and documents, supported PDF/TXT upload and storage, processing and reprocessing, embeddings and pgvector storage, scoped semantic retrieval, cited conversational RAG, persistent history with unavailable references, and the initial web workflows in FR-010.

**Excluded from the initial release** — Email verification, password recovery, OCR, microservices, Kubernetes, billing, collaborative knowledge bases, custom model training, mobile applications, and advanced RBAC.

## 10. Deferred decisions and material ambiguities

### Deferred system and architecture decisions

- Authentication mechanism, password hashing design, authorization enforcement, and public API contracts.
- Separately approved migration strategy for existing ownerless documents.
- File storage implementation, numerical upload limit, and validation strategy for supported formats and content failures.
- Background execution mechanism, automatic retry policy, and interrupted-processing recovery.
- Deletion consistency and recovery mechanisms for individual documents and knowledge bases, and storage of historical reference metadata.
- Embedding and LLM providers and models, integration interfaces, and test mocks. External data handling requires separate approval before transmission.
- Mandatory quality-check commands, the Docker Compose startup procedure, and frontend technology and interaction design. No numerical retrieval or answer quality thresholds are selected here.

### Material ambiguity

- **Upload validation boundary.** The system must validate supported format before acceptance and expose a processing failure when a content problem is discovered later. The validation contract must define which checks occur at each stage, including the treatment of PDFs with mixed scanned and extractable content. The approved PDF and UTF-8 TXT support policy and OCR exclusion still apply.
