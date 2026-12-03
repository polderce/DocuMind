# DocuMind

English · [Русский](README.ru.md)

DocuMind is a local-first, multi-user document workspace. It turns private,
text-bearing PDFs and UTF-8 text files into searchable passages and answers
questions with citations that link back to the source.

- Register and sign in, then create, rename, and delete private knowledge bases.
- Upload and download documents, monitor background processing, and retry failed jobs.
- Ask questions about a single document, one knowledge base, or your whole collection.
- Reopen conversations, inspect cited passages, and see saved quotes marked
  unavailable when their live sources are gone.

## Architecture

The React and TypeScript client uses Vite, Tailwind CSS, React Router, and
TanStack Query. NGINX serves the production bundle and proxies same-origin
`/api/*` requests to the Python 3.14 and FastAPI backend. SQLAlchemy, asyncpg,
and Alembic manage access to PostgreSQL and pgvector. A dispatcher publishes
durable processing work through Redis to a Celery worker. SeaweedFS provides
private S3-compatible file storage. The worker and API call native macOS
Bionic for embeddings and answer generation.

[Architecture](docs/architecture.md) · [API contracts](docs/api-contracts.md) ·
[Decision records](docs/adr/) · [Roadmap](docs/roadmap.md)

## Start locally

Use Docker Desktop and Docker Compose on macOS. For indexing and answering
questions, install the two models and start the
[native Bionic runtime](docs/setup.md#interactive-bionic-runtime). That
procedure loads one model at a time with the verified context and runtime
settings. The app can start and pass its health checks before inference is
available.

From the repository root, create a private `.env.fullstack` once.

```sh
(
  set -eu
  umask 077
  set -C
  {
    printf 'DEV_POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 24)"
    printf 'DEV_REDIS_PASSWORD=%s\n' "$(openssl rand -hex 24)"
    printf 'DEV_S3_SECRET_KEY=%s\n' "$(openssl rand -hex 24)"
    printf 'AUTH_JWT_SECRET=%s\n' "$(openssl rand -hex 32)"
  } > .env.fullstack
)
```

```sh
fullstack() {
  docker compose -p documind-local --env-file .env.fullstack \
    -f compose.yaml -f compose.backend.yaml -f compose.web.yaml "$@"
}
fullstack config --quiet
fullstack build migrate web
fullstack up -d --no-build --wait --wait-timeout 120
fullstack ps -a
curl --fail http://127.0.0.1:8080/api/
```

Open [http://127.0.0.1:8080](http://127.0.0.1:8080) and create an account. Set
`DOCUMIND_WEB_PORT` before running Compose if port 8080 is in use, and use that
port for the browser and health check. Only the web service publishes a host
port. The `documind-local` project has its own network and volumes. The
migration service applies the bundled revisions and should exit with code 0.
Keep the environment file for subsequent starts with the same volumes. Use
`fullstack stop` to stop the services and retain their data.

[Native backend and development setup](docs/setup.md) · [Vite setup](web/README.md)

## Authentication

Each page keeps the access and refresh tokens in memory for that page instance.
Reloading or opening another tab requires signing in again. Protected requests
share a single refresh when the access token nears expiry or the API rejects
it as invalid. The API rotates the refresh token. A failed or ambiguous refresh
ends the local session.

Signing out immediately cancels private requests, clears the query cache and
drafts, and asks the API to revoke the refresh token family. An issued access
token remains valid until its existing expiry. Revocation failures appear on
the sign-in screen. [Detailed session lifecycle](web/README.md#authentication-and-session-lifecycle)

## Screenshots

The browser checks capture these views using generated accounts and synthetic
documents.

![Knowledge base with processed PDF and text documents](docs/screenshots/documents.png)

![Conversation with a sourced answer](docs/screenshots/conversation.png)

![Conversation history showing an unavailable source after deletion](docs/screenshots/unavailable-source.png)

## Verification

- For the backend quality gate, configure the [isolated test stack](docs/setup.md#on-demand-testing)
  and run `./scripts/check-backend.sh`.
- For the frontend quality gate, in `web/`, run `npm ci`, `npm run typecheck`,
  `npm run lint`, `npm test`, and `npm run build`.
- For browser verification, follow the [deterministic and native Bionic procedures](web/README.md#verification).
- Release evidence is in the [WEB-002 results and SRS traceability](docs/release-verification.md),
  [backend readiness](docs/evaluation.md#rag-005-backend-readiness-gate), and
  [RAG evaluation](docs/evaluation.md#rag-004-conversational-rag-evaluation).

## Known limitations

- PDFs need an extractable text layer. Scanned documents, encrypted PDFs, and
  OCR are outside the current scope.
- The packaged configuration targets local, loopback-only use on macOS with
  Docker Desktop and native Bionic. An Internet-facing deployment would need
  separate environment and HTTPS configuration.
- Answer quality depends on the local model and available passages. The
  existing evaluation records abstentions on answerable questions and a
  cross-language failure. [RAG-004.1 results](docs/evaluation.md#before-and-after)
