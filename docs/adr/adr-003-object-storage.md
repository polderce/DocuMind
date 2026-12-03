# ADR-003 — Private S3-compatible object storage

**Status** — Accepted

**Context.** Uploaded files need private durable storage, while PostgreSQL owns searchable metadata and relationships. The local deployment must incur no additional cost.

**Decision.** Use private buckets and application-generated unique object keys through an S3-compatible storage interface. PostgreSQL stores metadata and object references. Authorize file access and handle partial upload and deletion failures safely. Select the free local implementation and SDK during design.

**Alternatives considered.** Store files on a mounted filesystem or store binary content directly in PostgreSQL.

**Consequences and trade-offs.** The storage interface separates business logic from the selected implementation. Cross-store writes and deletion require explicit failure recovery and verification of the selected implementation's compatibility.

**Verification strategy.** Check unauthorized access denial, object key uniqueness, partial write failures, successful artifact removal, and cleanup recovery with isolated storage.

**Related SRS requirements.** `FR-002`–`FR-004`, `FR-013`, `FR-014`, `NFR-001`, `NFR-010`. [SRS](../requirements.md)
