# AGENTS.md

## 1. Project Overview

DocuMind is an educational backend project for a developer portfolio. Agents
work in small, reviewable increments under developer oversight.

The current API manages document metadata in PostgreSQL. Planned capabilities
include PDF and TXT upload, text extraction and chunking, embedding generation,
vector storage with pgvector, semantic search, and LLM-backed
retrieval-augmented generation (RAG).

Use these documents as sources of project context:

- [Software Requirements Specification](docs/requirements.md) for product scope
  and acceptance criteria.
- [System Architecture](docs/architecture.md) and [accepted ADRs](docs/adr/)
  for architecture, module boundaries, and deferred technical decisions.
- [Roadmap](docs/roadmap.md) for release sequencing and task dependencies.
- [Backend API Contracts](docs/api-contracts.md) for approved v0.2.0 API,
  authentication, and ownership migration contracts.

## 2. Technology Stack

Python, FastAPI, Pydantic and Pydantic Settings, async SQLAlchemy with asyncpg,
PostgreSQL, Alembic, uv, and Ruff. Use `pyproject.toml` and `uv.lock` as the
sources for Python requirements and dependency versions.

## 3. Architecture Rules

- Keep the modular monolith as the target architecture. Introduce module
  boundaries as features need them and favor the simplest design that fits.
- Follow the existing project structure. Keep HTTP handling, validation,
  persistence, and business logic at appropriate boundaries.
- Preserve public API contracts and compatibility unless a change is approved.

## 4. Development Workflow

- **Analysis** — Inspect, investigate, and plan without modifying files.
- **Scoped Implementation** — When implementation is explicitly authorized,
  provide a brief plan before editing. Proceed within the approved scope
  without requesting confirmation again. Keep the diff small and preserve
  unrelated work.
- **Critical Changes** — Obtain explicit developer approval before changing
  architecture, dependencies, public API contracts, database schemas,
  infrastructure, or security settings, or performing destructive operations.
  Explain the need and alternatives before requesting approval to add or install
  a dependency.

If implementation requires work beyond the authorized scope, stop and request
approval before proceeding.

## 5. Coding Standards

- Follow project conventions and Ruff settings. Write readable, typed Python
  with English identifiers, comments, and docstrings.
- Validate external input at the API boundary. Keep API validation, ORM mappings,
  and database constraints consistent when changing data behavior.
- Keep transaction boundaries clear and handle failures without exposing
  internal error details to clients.

## 6. Testing Requirements

- Add or update targeted tests for meaningful behavior changes. Run relevant
  tests and lint checks before submitting changes for review.
- Never weaken assertions, remove meaningful coverage, or skip a failing check
  merely to obtain a passing result.
- Integration tests must use an explicitly configured, isolated test database.
  Never fall back to the development database when test configuration is missing.
  If test database isolation cannot be confirmed, fail before any write, including
  fixture setup or migrations.

## 7. Database & Infrastructure

- Use Alembic for approved schema changes. Review upgrade and downgrade behavior,
  flag data-loss risks, and verify migrations on the isolated test database.
- Obtain explicit developer authorization before modifying the primary database,
  including applying migrations. Approval to edit a migration does not authorize
  running it against the primary database.
- Obtain explicit approval before changing Docker infrastructure or deleting
  containers, volumes, or data.

## 8. Security & Permissions

- Use the least privilege needed for the task. Obtain approval before escalating
  privileges.
- Never read or disclose `.env` contents, secrets, or credentials. Refer to
  configuration keys by name and keep sensitive values out of code, logs, test
  fixtures, and reports.
- Obtain explicit developer authorization before committing, pushing, or merging.

## 9. Definition of Done

A change is ready for developer acceptance when it meets the approved scope,
the diff has been reviewed, and applicable checks have been run. The developer
decides whether to accept a change with failed or incomplete checks.

Every implementation report includes:

- Summary of changes.
- Modified files.
- Verification commands and actual results.
- Deviations from the approved plan.
- Remaining risks and incomplete checks.

Never report an unexecuted check as passed.

## 10. Communication Rules

- Communicate with the developer in Russian. Use English for code, technical
  documentation, and authorized Git commit messages.
- Distinguish observed facts from assumptions and recommendations. Cite relevant
  file paths and report verification results accurately.
- Ask for input when approval is required or missing information materially
  affects the result.
