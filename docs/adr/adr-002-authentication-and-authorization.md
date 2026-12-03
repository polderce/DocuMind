# ADR-002 — Email/password authentication and ownership authorization

**Status** — Accepted

**Context.** Multiple users need private resources and revocable authentication. The initial release excludes advanced RBAC.

**Decision.** Use Argon2id password hashing, expiring JWT access tokens, and opaque random refresh tokens stored hashed in PostgreSQL. Support refresh expiry, rotation, and revocation. Authorize resource operations by verified ownership.

**Alternatives considered.** Server-side sessions, or JWTs for both access and refresh credentials.

**Consequences and trade-offs.** Refresh credentials have durable lifecycle state. Access-token validation and revocation semantics need an explicit design, especially when an access token remains valid after refresh revocation.

**Verification strategy.** Verify password hashing, invalid and expired credentials, rotation and revocation, concurrent refresh behavior once specified, and cross-user denial for all private resources and derived outputs.

**Related SRS requirements.** `FR-001`, `FR-002`, `FR-007`–`FR-009`, `FR-013`–`FR-015`, `NFR-001`, `NFR-007`. [SRS](../requirements.md)
