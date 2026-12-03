# Dependency setup

Run the commands below from the repository root with uv installed. Use Python
3.14 for local development. If it is unavailable locally, install it with
`uv python install 3.14`.

```sh
uv sync --locked --python 3.14
```

This creates or synchronizes `.venv` with the runtime dependencies and the
default `dev` group (Ruff, pytest, pytest-asyncio, and HTTPX). To synchronize an
environment without the `dev` group, run `uv sync --locked --no-dev --python 3.14`.
Run the same sync command after pulling changes to the lockfile. `--locked`
fails if the lockfile needs to be updated.

## Web application

See the [root startup guide](../README.md#start-locally) for the full Compose
stack with a production frontend and same-origin API routing. The
[web setup guide](../web/README.md) covers the Vite client, session behavior,
and both browser checks.

## Updating dependencies

Declare runtime dependencies in `[project].dependencies` and development and
test dependencies in `[dependency-groups].dev` in `pyproject.toml`. After
editing the declarations, run `uv lock --python 3.14` to update `uv.lock`, then
`uv sync --locked --python 3.14` to install the result. To intentionally upgrade
a specific dependency, run `uv lock --python 3.14 --upgrade-package <package>`.

Use `uv lock --check` to verify that the lockfile matches the declarations.
Review changes to `pyproject.toml` and `uv.lock` together and keep both files
under version control.

## Verified environment

Runtime and development dependency installation was verified with uv 0.13.0
and CPython 3.14.4 on macOS 27.2.1 (arm64).

## Local infrastructure

Use Docker Compose v2 or later. The stacks publish their ports on
`127.0.0.1` and use separate Compose projects, default networks, named volumes,
and credentials.

| Service | Development | On-demand test |
|---|---|---|
| PostgreSQL | `5435/documind`, role `documind_dev` | `5434/documind_test`, role `documind_test` |
| Redis | `6379`, password authentication | `6380`, ACL user `documind-test`, database 0 |
| S3 | `http://127.0.0.1:8333`, bucket and access key `documind-dev` | `http://127.0.0.1:8334`, bucket and access key `documind-test` |

Both stacks use the same pinned PostgreSQL 18 image with pgvector. Each stack
has a dedicated `postgres18` volume mounted at `/var/lib/postgresql`. Redis runs
from the official Alpine image. [SeaweedFS](https://github.com/seaweedfs/seaweedfs/releases/tag/4.56)
provides the S3 API in a single `weed mini` container, with an Apache-2.0
license and a native [Linux ARM64 image](https://hub.docker.com/r/chrislusf/seaweedfs/tags).
Its local private buckets require no hosted account. Use path-style S3
addressing and region `us-east-1`.

### Development

Create a private `.env.infra` with independently generated values. Run the
following block once with the file absent.

```sh
(
  set -e
  umask 077
  set -C
  dev_pg_password="$(openssl rand -hex 24)"
  {
    printf 'DEV_POSTGRES_PASSWORD=%s\n' "$dev_pg_password"
    printf 'DATABASE_URL=postgresql+asyncpg://documind_dev:%s@127.0.0.1:5435/documind\n' "$dev_pg_password"
    printf 'DEV_REDIS_PASSWORD=%s\n' "$(openssl rand -hex 24)"
    printf 'DEV_S3_SECRET_KEY=%s\n' "$(openssl rand -hex 24)"
  } > .env.infra
)
docker compose -p documind-dev -f compose.yaml --env-file .env.infra up -d --wait &&
  DOCUMIND_ENV=development uv run alembic upgrade head &&
  DOCUMIND_ENV=development uv run fastapi dev app/main.py
```

Development settings load `.env.infra` after `.env`. Clear any
`DATABASE_URL` exported in the shell before running these commands so the URL
in `.env.infra` takes effect. `GET /` checks PostgreSQL connectivity.

```sh
docker compose -p documind-dev -f compose.yaml --env-file .env.infra ps
docker compose -p documind-dev -f compose.yaml --env-file .env.infra exec -T postgres \
  psql -U documind_dev -d documind -c "SELECT '[1,2]'::vector <-> '[1,2]'::vector;" \
  -c "SELECT version_num FROM alembic_version;"
```

Stop the Compose-managed development services and retain their volumes with
`docker compose -p documind-dev -f compose.yaml --env-file .env.infra stop`.
The historical `pg-container` on port `5433` retains its existing volume
and databases. The Compose development database starts empty before Alembic
applies the schema.

### Containerized backend on macOS

Run Bionic as described in [Local AI](#local-ai). Use the existing
`.env.infra` with independently generated hexadecimal infrastructure
passwords. Supply a stable, private `AUTH_JWT_SECRET` in the shell
environment or in `.env.infra`. Generate at least 32 random bytes and
encode them as at least 64 hexadecimal characters. Keep that value across
API restarts so existing access tokens remain usable.

The backend overlay runs Alembic against the database of the selected
Compose project. Use the development project only after obtaining approval
to migrate its database. Stop any native API, dispatcher, and worker
processes before switching that project to the containerized backend.

```sh
backend_compose() {
  docker compose -p documind-dev --env-file .env.infra \
    -f compose.yaml -f compose.backend.yaml "$@"
}
backend_compose build migrate
backend_compose up -d --no-build --wait --wait-timeout 120
backend_compose ps -a
curl --fail http://127.0.0.1:8000/
```

The four backend services share one image with Python 3.14 and the locked
runtime dependencies. The migration service waits for PostgreSQL and
should exit with status 0. FastAPI, the Celery worker, and the dispatcher
start after migration succeeds and Redis and S3 are healthy. The API binds
to host loopback on port 8000, and its health check probes PostgreSQL.
Inspect startup failures with `backend_compose logs migrate api worker dispatch`.
Container inference reaches Bionic through
`http://host.docker.internal:1235/v1`. The API health check leaves inference
idle.

To check container-to-host connectivity from the backend image while Bionic
is running on macOS loopback:

```sh
backend_compose exec -T api python -c \
  'import httpx; r = httpx.get("http://host.docker.internal:1235/v1/models", timeout=5, trust_env=False); r.raise_for_status(); print([m["id"] for m in r.json()["data"]])'
```

Use `backend_compose stop` to stop the stack and retain its data. For an
isolated container smoke run, select a fresh Compose project and fresh
credentials, disable host port publishing with a temporary overlay, and
use a project-local AI mock. Confirm the new project's network and volumes
before migrations. Keep the canonical integration checks on the separate
`documind-test` stack described below.

### Private document files

The API uses the development S3 endpoint, bucket, and access key from the
table by default, with `DEV_S3_SECRET_KEY` from the existing infrastructure
configuration. Use `S3_ENDPOINT`, `S3_BUCKET`, and `S3_ACCESS_KEY_ID` to
configure a different dedicated private, unversioned bucket. Keep the bucket
paired with its PostgreSQL database and reserve the `documents/` prefix for
DocuMind. `MAX_UPLOAD_BYTES` defaults to 25 MiB. The request limit also allows
64 KiB for multipart overhead.

Run one upload reconciliation pass with
`uv run --locked python -m app.documents.reconcile` using the same environment
as the API. The pass retries cleanup of unaccepted records older than five
minutes and removes unreferenced objects under the managed prefix. Run it
periodically to catch late writes from earlier attempts. A nonzero exit
signals that another pass is needed after recovery. Accepted pending work
remains in PostgreSQL for the dispatcher.

### Document dispatcher and worker

For native development, apply migrations to an approved database, start
Redis, and run these commands in separate terminals with the application's
database and broker settings.

```sh
uv run --locked python -m app.documents.dispatch
uv run --locked python -m app.documents.worker
```

Native development uses `DEV_REDIS_PASSWORD` from the existing infrastructure
configuration for Redis at `127.0.0.1:6379/0`. The
[backend overlay](#containerized-backend-on-macos) runs the same modules
with Compose service addresses and hexadecimal credentials. Test mode uses
the dedicated test settings and verifies service identity.

The dispatcher polls every two seconds for accepted documents whose next
action is due. PostgreSQL retains the pending record across publication
failures, Redis message loss, and dispatcher restarts. A publication
reservation becomes eligible again after 30 seconds if no worker claims it.
Restore the broker or restart a stopped dispatcher to resume delivery.

The worker uses Celery's solo pool with concurrency one and acknowledges
messages after execution. Each delivery tries to claim the next attempt in
PostgreSQL. Duplicate and outdated deliveries leave the document unchanged.
The claim and result are committed in independent database sessions. Work
runs outside the transactions, with a 30-second processing timeout and a
60-second lease. After a worker interruption, the dispatcher recovers the
expired lease. Both a failed attempt and an expired lease wait 5 seconds
before the second attempt and 10 seconds before the third. After the third
failure or expiry, the owner sees `failed` with `Document processing failed`.
Broker publication failures do not spend a processing attempt.

Claim and completion both check acceptance and document and knowledge base
deletion markers under the same lock order as deletion. Completion also
checks the attempt number and lease. The processor extracts and chunks text,
then stores the passages and their embeddings for retrieval.

Use SIGTERM to stop the dispatcher and worker. If a worker exits during
processing, keep the dispatcher running and restart the worker. Before
downgrading the revision, stop accepting uploads and let the worker finish
pending attempts, then stop both processes. The downgrade rejects
`processing` rows and `pending` rows with a recorded attempt.

### API diagnostics

The API generates an `X-Request-ID` for each handled request and includes it
in the response. A database outage returns HTTP 503 with
`{"detail": "Database unavailable"}`. Other database failures return HTTP 500
with `{"detail": "Internal server error"}`. Find the corresponding
`database_failure` event using the response's request ID. The event also
includes the HTTP method, route template, and status code. The API engine and
pool suppress their own logs, and the diagnostic omits SQL, parameter values,
credentials, and exception details.

### Local AI

Run Bionic on macOS with its API bound to `127.0.0.1:1235`. The built-in
adapter setting `AI_BASE_URL` defaults to `http://127.0.0.1:1235/v1`. For a
Docker Desktop container, use `AI_BASE_URL=http://host.docker.internal:1235/v1`
and keep the same loopback listener. These are the two supported URLs. Both
routes can be checked with `GET /v1/models`. [Docker Desktop networking](https://docs.docker.com/desktop/features/networking/networking-how-tos/#connect-a-container-to-a-service-on-the-host)

The adapters use the installed model IDs shown below. In an inference session,
load only one model at a time and inspect the active model with `lms ps`.
The flags apply to the temporary model instance.

| Model | Initial load parameters |
|---|---|
| `text-embedding-qwen3-embedding-0.6b` | `--context-length 2048 --gpu off` |
| `qwen/qwen3.5-9b` | Standard LM Studio MLX 1.15.2 with `--context-length 4096 --parallel 1` |

```sh
lms ps
lms load text-embedding-qwen3-embedding-0.6b --context-length 2048 --gpu off --ttl 300
# Send synthetic embedding requests before switching models.
lms unload text-embedding-qwen3-embedding-0.6b
lms runtime ls  # Verify that mlx-llm 1.15.2 is selected for MLX.
lms load qwen/qwen3.5-9b --context-length 4096 --parallel 1 --ttl 300
# Send synthetic generation requests with max_tokens=512.
lms unload qwen/qwen3.5-9b
```

Set `EMBEDDING_CHUNK_BYTES` on the worker to tune passage size (default
1536, allowed range 4–1984). Qwen's byte-level BPE uses at most one token per
input UTF-8 byte; the maximum reserves 64 tokens in the verified 2048-token
context. Passages are non-overlapping and prefer whitespace boundaries in
the second half of a window. PDF chunks stay within one page. Page numbers
are one-based; offsets are zero-based, end-exclusive character positions
within extracted page text or decoded TXT. Chunks link to their private
document and store 1024-dimensional vectors for cosine distance.

The LLM adapter reserves up to 512 output tokens. Keep the prompt and chat
template within the remaining 3584 tokens at the target context size. Share one
`LocalAIClient` between the adapters so each process sends one request at a
time. On the 18 GiB target Mac, the MLX worker reached an observed footprint
of 6.80 GiB. The short streaming probe delivered its first token in 0.54 s
and decoded at 28.3 tokens/s. Keep the two models loaded in separate sessions.

The adapters are available for explicit use. API startup leaves inference
idle. The local client bypasses environment proxies, rejects redirects, and
supports only the local provider. Use synthetic input for manual checks and confirm
Bionic's server-side logging behavior before using private content. See the
[DOC-001 evaluation](evaluation.md) for observed resource limits.

#### Interactive Bionic runtime

The browser workflow needs document and query embeddings plus answer
generation. Bionic 1.2.4+8 returned HTTP 400 when it attempted to load the
embedding model with its automatic settings on the verification Mac.
The local model switcher uses the explicit load parameters above, serializes
the calls, and unloads the previous model before switching. Both listeners
bind to loopback. DocuMind keeps its existing API endpoint on port 1235.

With the required models installed, `lms` and `uv` in your PATH, and no
models loaded, run this from the repository root. Start the server on
1236 with the existing server stopped.

```sh
lms server start --port 1236 --bind 127.0.0.1
uv run --locked uvicorn scripts.serve_local_ai:app --host 127.0.0.1 --port 1235
```

Keep the switcher running while using the app. To stop it, press Ctrl+C
and check `lms ps`. If it was killed before shutdown, unload any remaining
verification model with `lms unload <model-id>`. Then run `lms server stop`
if the server was started for DocuMind. Use the direct port-1235 Bionic
listener and no switcher for the manual adapter and evaluation procedures
above.

### On-demand testing

Create a private `.env.test` once. The endpoint values are required and pinned
to the dedicated local stack. Each test secret must be a distinct lowercase
hexadecimal value from 32 to 64 characters. Generate new test secrets
independently of development credentials.

```sh
(
  umask 077
  set -C
  {
    printf '%s\n' \
      'DOCUMIND_ENV=test' \
      'TEST_POSTGRES_TARGET=127.0.0.1:5434/documind_test' \
      'TEST_REDIS_ENDPOINT=127.0.0.1:6380' \
      'TEST_S3_ENDPOINT=http://127.0.0.1:8334' \
      'TEST_S3_BUCKET=documind-test'
    printf 'TEST_POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 24)"
    printf 'TEST_REDIS_PASSWORD=%s\n' "$(openssl rand -hex 24)"
    printf 'TEST_S3_SECRET_KEY=%s\n' "$(openssl rand -hex 24)"
  } > .env.test
)
```

Run the complete backend quality gate from the repository root with Docker
running and `.env.test` configured.

```sh
./scripts/check-backend.sh
```

The script runs Ruff lint and format checks and the unit suite, validates
`.env.test` before starting Docker services, and runs the integration suite.
It stops the test services on exit and retains their volumes and credentials.
Reserve the `documind-test` volumes for this suite. Migration downgrades
require an empty database outside each test's own fixtures. The browser
test keeps its synthetic data in the separate `documind-browser-test`
project.
For unit-only work, `uv run --locked pytest tests/unit` runs the isolation
regressions and the deterministic embedding and LLM doubles without live
services, LM Studio, or external APIs.

pytest selects test mode automatically. Before integration fixtures run, it
checks the PostgreSQL identity and pgvector, authenticates to the dedicated
Redis ACL user, and verifies the private S3 bucket namespace. The integration
suite applies the existing Alembic revisions and exercises the documents API
against the real test database. Diagnostic regressions simulate connection,
query, commit, and session cleanup failures without making network calls or
writes. Alembic and application sessions independently
verify isolation before database writes. The smoke test removes the row it
creates. Future fixtures that dispatch jobs or access objects must complete
`verify_test_isolation` before those operations.

The test project's `postgres18` volume is independent of any earlier
PostgreSQL 16 volume. Keep the credentials for retained volumes because
initial credentials and SQL apply only when the PostgreSQL data directory
is empty.

## Continuous integration

The [Backend CI workflow](../.github/workflows/backend.yml) runs on pushes to
`main` and pull requests targeting `main`. New runs cancel in-progress runs
for the same ref. Its single job uses a standard GitHub-hosted `ubuntu-24.04`
runner (`linux/amd64`), which is free for public repositories and uses the
included Actions minutes for private repositories. Keep the GitHub Actions
budget at zero if the repository is private and must stay within its free
allowance. The PostgreSQL/pgvector, Redis, and SeaweedFS images in
`compose.test.yaml` all publish `linux/amd64` manifests.

The job selects Python 3.14 with uv and runs `./scripts/check-backend.sh`.
The script uses the committed `uv.lock` with `--locked` and propagates any
failed check. uv uses a writable cache under the runner's temporary directory
with GitHub cache persistence disabled. If the default uv cache is inaccessible
locally, run the gate with a writable directory selected via `UV_CACHE_DIR`.

Each job generates and masks fresh test-only credentials in a private
`.env.test`. The gate starts the isolated PostgreSQL, Redis, and S3 stack and
verifies its identity before integration tests can write. AI tests use the
existing deterministic doubles and require neither LM Studio nor external
AI APIs. The final workflow step removes the test containers, network,
volumes, and credentials after success or failure. GitHub discards the runner
VM when the job ends, including when a run is cancelled.

The separate [Frontend CI workflow](../.github/workflows/frontend.yml) runs
on the same events. It uses Node.js 24.15.0 and the npm lockfile to run type
checking, lint, Vitest with mocked API responses, and the production build.
The [browser checks](../web/README.md#verification) run locally against
isolated services.
