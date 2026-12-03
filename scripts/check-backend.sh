#!/bin/sh
set -eu

cd "$(dirname "$0")/.."

uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest tests/unit

export DOCUMIND_ENV=test
uv run --locked --env-file .env.test python -m app.core.isolation --config-only

test_compose() {
    docker compose -p documind-test -f compose.test.yaml --env-file .env.test "$@"
}

stop_test_services() {
    result=$?
    trap - 0
    if ! test_compose stop; then
        result=1
    fi
    exit "$result"
}

trap stop_test_services 0
trap 'exit 130' INT
trap 'exit 143' TERM
test_compose up -d --wait --wait-timeout 120
uv run --locked --env-file .env.test pytest tests/integration
