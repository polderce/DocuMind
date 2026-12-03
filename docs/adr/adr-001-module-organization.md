# ADR-001 — Feature-first modular monolith

**Status** — Accepted

**Context.** The current backend is small and organized around technical layers. Upload, processing, retrieval, and conversations introduce distinct responsibilities while sharing ownership rules and durable state.

**Decision.** Organize the codebase around `auth`, `knowledge`, `documents`, `processing`, `retrieval`, `conversations`, and `rag`. Use explicit feature interfaces and shared configuration, database infrastructure, and integration adapters. Refactor incrementally and add layers where a concrete need justifies them.

**Alternatives considered.** Retain horizontal technical folders as the primary organization, or split features into independently deployed services.

**Consequences and trade-offs.** Feature boundaries support focused tests and local changes. Shared persistence simplifies deployment but still requires controls on cross-module data access.

**Verification strategy.** Review dependency directions and check for import cycles. Verify cross-module workflows and preserve existing API behavior through approved contract transitions.

**Related SRS requirements.** `FR-002`, `FR-005`, `FR-007`–`FR-010`, `NFR-001`, `NFR-006`, `NFR-009`. [SRS](../requirements.md)
