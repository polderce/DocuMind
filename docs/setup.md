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
from the official Alpine image. [SeaweedFS](https://github.com/seaweedfs/seaweedfs/tree/4.56)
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

Validate configuration, start the dedicated Compose project, and verify all
three live services before applying the existing Alembic revisions.

```sh
DOCUMIND_ENV=test uv run --env-file .env.test python -m app.core.isolation --config-only &&
  docker compose -p documind-test -f compose.test.yaml --env-file .env.test up -d --wait &&
  DOCUMIND_ENV=test uv run --env-file .env.test python -m app.core.isolation &&
  DOCUMIND_ENV=test uv run --env-file .env.test alembic upgrade head
```

The live preflight verifies the PostgreSQL database, role and initialization
marker, a pgvector distance query, the authenticated Redis ACL user, and the
private S3 bucket namespace using a signed bucket listing. Test-mode database
sessions and Alembic independently verify service identities before handing
control to application or migration code. Test migrations require online
verification. pytest selects test mode automatically. Future fixtures that
dispatch jobs or access objects must complete `verify_test_isolation` with
dedicated test settings before those operations.

Run the FND-002 regression checks with `uv run pytest tests/test_isolation.py`.
They require no live services. To stop the on-demand stack and retain its
volumes, run `docker compose -p documind-test -f compose.test.yaml --env-file .env.test stop`.
Keep the credentials for the retained volumes. PostgreSQL applies its initial
credentials and initialization SQL only when its data directory is empty.
The new `postgres18` volumes are independent of any earlier PostgreSQL 16
volumes, which can remain in place.
