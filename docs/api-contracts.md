# DocuMind v0.2.0 backend contracts

**Status** — Approved in CORE-001. CORE-002 implements authentication. The
ownership, upload, and deletion contracts take effect in CORE-003–CORE-005.

See the [SRS](requirements.md), [architecture](architecture.md),
[accepted ADRs](adr/), and [roadmap](roadmap.md).

## REST API

`kb` and `doc` denote UUID path parameters. All knowledge base and document
operations and `GET /auth/me` require `Authorization: Bearer <access_token>`.
For protected resources, missing or invalid access credentials return `401
invalid_access_token` with `WWW-Authenticate: Bearer`. An absent or foreign
resource returns `404`. Refresh and logout authenticate with the refresh token.

| Method and path | Request | Success | Operation-specific errors |
| --- | --- | --- | --- |
| `POST /auth/register` | `Credentials` | `201 User` | `409 email_already_registered` |
| `POST /auth/login` | `Credentials` | `200 TokenPair` | `401 invalid_credentials` |
| `POST /auth/refresh` | `{refresh_token}` | `200 TokenPair` with rotated credentials | `401 invalid_refresh_token` |
| `POST /auth/logout` | `{refresh_token}` | `204` with no body, including for unknown, expired, or revoked tokens | Common errors |
| `GET /auth/me` | Bearer token | `200 User` | `401 invalid_access_token` |
| `POST /knowledge-bases` | `{name}` | `201 KnowledgeBase` | Common errors |
| `GET /knowledge-bases` | `limit`, `offset` | `200 KnowledgeBase[]` | Common errors |
| `GET /knowledge-bases/{kb}` | — | `200 KnowledgeBase` | `404` |
| `PATCH /knowledge-bases/{kb}` | `{name}` | `200 KnowledgeBase` | `404`, `409 deletion_in_progress` |
| `DELETE /knowledge-bases/{kb}` | `confirm=true` when non-empty | `204` after cleanup | `404`, `409 confirmation_required`, `503 deletion_incomplete` |
| `GET /documents/` | Optional `knowledge_base_id`, `limit`, `offset` | `200 Document[]` | `404` for an absent or foreign base filter |
| `GET /documents/{doc}` | — | `200 Document` | `404` |
| `POST /knowledge-bases/{kb}/documents` | `multipart/form-data` with one `file` part | `202 Document` with `status=pending` and `Location: /documents/{doc}` | `404`, `409 deletion_in_progress`, `413 file_too_large`, `415 unsupported_file`, `503 upload_unavailable` |
| `GET /documents/{doc}/content` | — | `200` with the original file streamed as an attachment | `404`, `409 deletion_in_progress`, `503 file_unavailable` |
| `POST /documents/{doc}/reprocess` | — | `202 Document` with `status=pending` and `Location: /documents/{doc}` | `404`, `409 document_not_failed`, `409 deletion_in_progress` |
| `DELETE /documents/{doc}` | — | `204` after cleanup | `404`, `409 deletion_in_progress` when the parent base is being deleted, `503 deletion_incomplete` |
| `POST /retrieval/search` | `SearchRequest` with bearer token | `200 SearchHit[]` | `404 not_found`, `409 deletion_in_progress`, `422 validation_error`, `503 embedding_unavailable` |
| `POST /conversations` | `{scope}` | `201 Conversation` | `404 not_found`, `409 deletion_in_progress` |
| `GET /conversations` | `limit`, `offset` | `200 Conversation[]` | Common errors |
| `GET /conversations/{id}/messages` | `limit`, `offset` | `200 ConversationHistory` | `404 not_found` |
| `GET /conversations/{id}/messages/{message_id}/citations/{chunk_id}` | — | `200 {available, text}` | `404 not_found` |
| `POST /conversations/{id}/questions` | `{query}` | `201 {question, answer}` | `404 not_found`, `409 scope_unavailable`, `409 deletion_in_progress`, `409 turn_in_progress`, `422 validation_error`, `502 invalid_rag_response`, `503 rag_unavailable` |

### Schemas and errors

- `Credentials` contains JSON strings `email` and `password`. Normalize
  email by trimming and lowercasing, then check ASCII syntax and a length
  of at most 254 characters. Registration passwords contain 15–128 Unicode
  characters. Login accepts 1–128 characters for credential verification.
  Verify passwords as supplied, including whitespace, with no composition rules.
- `User` contains `id`, `email`, and `created_at`.
- `TokenPair` contains `access_token`, `token_type: "bearer"`,
  `expires_in: 600`, `refresh_token`, and `refresh_expires_at`. Auth
  responses use `Cache-Control: no-store`. Refresh and logout accept a
  nonempty JSON string up to 256 characters for `refresh_token`.
- `KnowledgeBase` contains `id`, `name`, `created_at`, `updated_at`, and
  `deletion_state`. Trim names to 1–100 characters and reject control
  characters. Duplicate names are allowed.
- `Document` contains `id`, `knowledge_base_id`, `filename`, `content_type`,
  `file_size` in bytes, `status`, `error_message`, `deletion_state`,
  `created_at`, and `updated_at`. Processing states are `pending`,
  `processing`, `completed`, and `failed`. Only `failed` exposes a safe
  `error_message`; the other states use `null`. Deletion states are
  `active` and `deleting`; a document inherits the effective deletion
  state of its base. The owner can inspect metadata during deletion.
- Timestamps use RFC 3339 in UTC. Lists use `created_at DESC, id DESC`.
  `limit` defaults to 50 and accepts 1–100. `offset` defaults to 0.
  `confirm` accepts `true` and `false`, defaulting to `false`.
- Invalid JSON, fields, path or query values, extra JSON fields, and malformed
  multipart produce `422 validation_error`. Errors use
  `{"error":{"code":"…","message":"…","request_id":"…"}}`, with the same ID in
  `X-Request-ID`. Dependency failures return `503`; unexpected failures return
  `500 internal_error`. Responses and diagnostics omit credential values,
  object keys, and raw exception details. Existing document routes retain their
  current behavior and diagnostics until the approved CORE-003 cutover.

### Direct retrieval (DOC-004)

`SearchRequest` contains a non-blank `query` string, a `scope` object, and an
optional integer `limit` from 1 to 100 (default 10). The query may contain at
most 1892 UTF-8 bytes. The local adapter adds the verified Qwen instruction
and newline within the embedding context budget. Queries beyond the byte
limit are rejected. Valid queries are passed through as supplied.

| Scope | JSON object |
| --- | --- |
| One document | `{"type":"document","document_id":"<UUID>"}` |
| One knowledge base | `{"type":"knowledge_base","knowledge_base_id":"<UUID>"}` |
| All of the authenticated user's documents | `{"type":"collection"}` |

A selected foreign or absent resource, including an unaccepted document,
returns `404`. A selected owned resource affected by deletion returns
`409 deletion_in_progress`. Search ranks only accepted, completed
documents belonging to the caller within the scope, with both document
and knowledge base active when the search runs. An empty eligible set
returns `200 []`. The ranking query applies those conditions even if
eligibility changed during embedding.

Each `SearchHit` contains `chunk_id`, `document_id`, `knowledge_base_id`,
`filename`, `text`, zero-based chunk `ordinal`, `page_number` (one-based for
PDF, null for TXT), and `start_offset` and `end_offset` (zero-based character
positions in extracted page text or decoded TXT, with exclusive end).
`cosine_distance` is pgvector's exact cosine distance, one minus cosine
similarity, from 0 to 2 with smaller values meaning closer matches.
Sort by ascending distance, then ascending chunk UUID, before applying
the result limit. Retrieval responses use `Cache-Control: no-store`.

### Persistent conversations and historical references (RAG-002, RAG-003)

- All routes require the access bearer token and return `Cache-Control: no-store`.
  Lists contain only the caller's conversations. A foreign or absent
  conversation returns `404 not_found`.
- `Conversation` contains `id`, `scope`, and `created_at`. Creation uses the
  direct retrieval scope objects and target checks. An accepted document can
  be selected before processing completes. Scope and target UUID are fixed
  at creation. The question body accepts only `query`, subject to the direct
  retrieval byte limit and the RAG prompt budget. Retrieval selects up to
  10 currently eligible hits.
- `ConversationHistory` adds `messages` to `Conversation`. Both reads use
  the common limit and offset. The conversation list uses newest first.
  History uses ascending per-conversation message position, starting at 1.
  History remains readable by the owner after target deletion. A new
  question returns `409 scope_unavailable` for a deleted target or
  `409 deletion_in_progress` for a target affected by a deletion marker.
- A message contains `id`, `position`, `created_at`, `role`, `status`, `text`,
  and `citations`. A `user` message stores the query with null status and an
  empty citation list. An `assistant` message with `answered` contains the
  answer text and at least one citation. With `insufficient_evidence`, it
  contains null text and an empty citation list. A citation stores
  `chunk_id`, `document_id`, `knowledge_base_id`, `filename`, `page_number`,
  `start_offset`, `end_offset`, and `quote` as recorded at answer time.
  Message responses also include a boolean `available` on each citation.
  It reflects whether the recorded chunk, document, and base still match a
  live source eligible for the owner and the conversation's fixed scope.
  A deletion marker, a missing source or chunk, or a non-completed document
  makes the citation unavailable. The stored quote and metadata stay visible.
- The citation route verifies conversation ownership, message membership and
  that the message cited the supplied chunk. A foreign or absent conversation,
  message or citation returns `404 not_found`. An available reference returns
  `{"available":true,"text":"..."}` with the current chunk text. An unavailable
  reference returns `{"available":false,"text":null}`. To find the historical
  quote and locator metadata, read the stored message. Original file downloads
  use the separately authorized document content route.
- Each successful request stores the two messages atomically, including
  results with insufficient evidence. Validation, provider failure, malformed
  generation, and scope errors leave the history unchanged. One turn at a
  time can write to a conversation. An overlapping submission receives
  `409 turn_in_progress`. POST has no idempotency key. After a lost response,
  inspect history before retrying.
- If any passage used to construct the prompt becomes ineligible during
  generation, discard the generated text and citations. Save an
  `insufficient_evidence` turn if the conversation scope is still active.
  A successful cited turn reflects source availability at its commit.

## Authentication and ownership

- Store passwords as individually salted Argon2id hashes. Login returns the
  same `401 invalid_credentials` for unknown emails and incorrect passwords.
- Access JWTs use HS256 and expire after 10 minutes. Verify the signature,
  configured issuer and audience, UUID `sub`, `iat`, `exp`, and
  `token_use=access`. Each issued JWT carries a unique `jti`. Provide
  `AUTH_JWT_SECRET` as a process environment
  variable containing a dedicated hex-encoded random key of at least 32 bytes.
  CORE-002 uses issuer `documind` and audience `documind-api`.
- Each login starts a refresh family with an absolute 30-day lifetime. Return
  32 random bytes as unpadded base64url and store only their SHA-256 digest.
  Serialize refresh and logout on the first token row in the family. Rotation
  marks the old token used and inserts its successor with the original expiry
  in one transaction. Reuse of a used token before expiry revokes the family
  before returning `401`, including concurrent reuse. Keep used digests
  through family expiry. Clients must serialize refresh requests and log in
  again if a retry after a lost response triggers revocation.
- Logout revokes the family for any known, unexpired token and is idempotent.
  A previously issued access JWT remains valid until its own expiry.
- Derive the actor from the verified JWT. Authorize documents through the
  owning knowledge base and verify ownership before resource reads or writes,
  downloads, processing operations, retrieval, and reference resolution.
  Ownership and document membership are immutable in v0.2.0.

## PostgreSQL data model

All IDs are UUIDs. Timestamps use `TIMESTAMPTZ`.

| Table | Columns and invariants |
| --- | --- |
| `users` | `id PK`, normalized `email VARCHAR(254) NOT NULL UNIQUE`, `password_hash TEXT NOT NULL`, `created_at NOT NULL`. |
| `refresh_tokens` | `id PK`, `user_id NOT NULL FK → users`, `family_id NOT NULL`, `token_hash BYTEA NOT NULL UNIQUE` (32 bytes), `created_at NOT NULL`, `expires_at NOT NULL`, nullable `used_at` and `revoked_at`. Composite FK `(family_id, user_id) → (id, user_id)` points to the root token whose `family_id = id`. Index on `family_id` and partial unique index on the unused, unrevoked token per family. |
| `knowledge_bases` | `id PK`, `owner_id NOT NULL FK → users`, `name VARCHAR(100) NOT NULL`, `created_at`, `updated_at`, nullable `deletion_started_at`. Index `(owner_id, created_at, id)`. |
| `documents` | Existing UUID and timestamps, `knowledge_base_id NOT NULL FK → knowledge_bases ON DELETE RESTRICT`, unique server-generated `object_key` replacing `storage_path`, `filename VARCHAR(255)`, canonical `content_type` checked as `application/pdf` or `text/plain`, positive `file_size`, checked processing `status`, nullable `error_message`, `accepted_at`, and `deletion_started_at`. Index `(knowledge_base_id, created_at, id)`. A null `accepted_at` identifies an internal upload record. |

A user owns many bases and a base contains many documents. Every document has
exactly one base and derives its owner through that base.

RAG-002 adds `conversations` with a UUID primary key, an owner FK, a checked
scope kind and target UUID, and a creation timestamp. `conversation_messages`
has a UUID primary key, a conversation FK with cascade, a unique
`(conversation_id, position)`, role, status, text, JSONB citation snapshots,
and a creation timestamp. Target UUIDs and citation snapshots are independent
of live document, base, and chunk rows.

## File intake, access, and deletion

1. Authorize the selected base before reading the upload body. Enforce a
   total request-body limit **before full multipart parsing**. Reject an
   oversized declared length early and count actual body bytes while reading,
   including requests without `Content-Length`. Allow a bounded amount of
   multipart overhead above `MAX_UPLOAD_BYTES`; independently enforce
   `MAX_UPLOAD_BYTES` on actual file bytes. Both size violations return
   `413 file_too_large`. The proposed default file limit is 25 MiB. An empty
   file returns `422`.
2. Require one file part, a 1–255 character filename without path separators
   or control characters, and a case-insensitive `.pdf` or `.txt` extension.
   Reject a conflicting declared MIME type with `415`; permit an absent
   type or `application/octet-stream`. Validate TXT as strict UTF-8. At
   intake, check PDF signature, parseable structure and page tree, at least
   one page, and absence of encryption. Reject failed format checks with
   `415`. A scanned PDF with no extractable text or damage first detected
   during background extraction becomes `failed` with a safe explanation.
   Mixed PDFs can succeed when at least one page yields nonblank text. OCR
   is outside scope.
3. Persist a private object key in an internal record before the S3 PUT.
   Confirm the PUT, then commit `accepted_at` and `pending` before returning
   `202`. Accepted pending rows form the durable handoff to a controlled
   consumer in CORE-004. Recover incomplete uploads using persisted keys and
   reconcile residual objects, including late PUTs after timeouts. Resolve
   an ambiguous commit against PostgreSQL before deleting an object.
4. Serve attachments from the private S3 bucket through the authorized API.
   Check acceptance and document/base deletion state before opening the
   stream. Use the validated content type, safe `Content-Disposition`, and
   `Cache-Control: private, no-store`. Once deletion is marked, deny new
   streams; an already-open authorized stream may finish.
5. Serialize deletion with uploads and mutations by locking the base before
   the document. Check non-empty base confirmation under the lock, then
   commit the deletion marker before removing artifacts. Delete objects
   idempotently from the private unversioned bucket. After file cleanup,
   remove live rows and applicable chunks and embeddings in PostgreSQL.
   Preserve the marker and object references on partial failure, return
   `503 deletion_incomplete`, and resume on a repeated DELETE. Require
   `confirm=true` on retries for a non-empty base. Return `204` only after
   all artifacts and live records have been removed.
6. Retrieval requires the current owner, requested scope, accepted upload,
   `completed` state, and active document and base. Late processing cannot
   publish a deleting document. Revalidate evidence before returning a
   generated answer. Preserve conversation history, old quotes, and historic
   reference metadata independently of live rows. Mark unavailable sources
   and check access on reference resolution.
7. Reprocessing is available to the owner of an active `failed` document.
   The transition to `pending` clears the error and starts a fresh retry
   cycle. Delivery tokens from previous cycles cannot claim or publish work.

Verify the existing SeaweedFS service with a path-style S3 client before
CORE-004. The recommended SDK and PDF parser are `boto3` and `pypdf`.

## Alembic and rollout

1. **CORE-002** adds `users` and `refresh_tokens` in `ce82bd67a914` on top
   of `4224be1b83b1`. The revision leaves all document rows and columns in
   place.
2. **CORE-003** locks `documents` against concurrent writes and verifies
   emptiness before ownership DDL. Abort and roll back if any row exists.
   Create `knowledge_bases`, enforce the mandatory document FK, and make
   document reads private. Remove the legacy `POST /documents/` accepting
   client-provided metadata and `storage_path`. Stop the old API during
   the migration and contract cutover.
3. **CORE-004** uses the same emptiness guard before replacing
   `storage_path` and introducing required file metadata and durable upload
   handoff. **CORE-005** adds deletion markers and cleanup. Real worker
   recovery, reprocessing, and historical-reference tests follow the roadmap.
4. The new Compose development database is empty. The preserved
   `pg-container` retains legacy ownerless data. No data migration is
   planned. Unexpected records halt the migration without deletion or
   inferred ownership.
5. Verify the migration chain on explicitly configured, positively identified
   isolated infrastructure before any separately authorized development
   migration. Exercise upgrade, rejection with unexpected rows for protected
   revisions, and downgrade/re-upgrade. Abort downgrades that would discard
   identity data, ownership, or other affected records.
6. **RAG-002** adds the conversation tables in `3b6c1a9e72d4` after
   `91dc42b7a316`. Upgrade leaves existing rows untouched. Downgrade locks both
   new tables and aborts if any conversations exist, including empty ones.
