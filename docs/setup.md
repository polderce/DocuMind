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
