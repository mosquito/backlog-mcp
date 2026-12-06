# Development

This page explains how to set up a working copy, run the checks that CI runs, and build this
documentation.

## Requirements

- Git with [Git LFS](https://git-lfs.com/).
- [uv](https://docs.astral.sh/uv/). The project requires Python 3.14 or later.
- Node.js for the tests of the browser console. CI uses Node.js 22.
- Docker, only for `make docker-build`.

## Clone the repository

Git LFS stores these files:

- the model weights, `src/backlog_mcp/model/*.safetensors`;
- the tokenizer, `src/backlog_mcp/model/tokenizer.json`;
- the vendored JavaScript of the console, `src/backlog_mcp/static/vendor/*.js` and `*.mjs`.

The tests read these files. Without them, a clone holds small pointer files, and the semantic
search tests fail. Install Git LFS before you clone, then fetch the files:

```bash
git lfs install
git clone https://github.com/mosquito/backlog-mcp.git
cd backlog-mcp
git lfs pull
```

`git lfs ls-files` lists the LFS files of the working copy.

## Install the dependencies

```bash
make sync
```

`make sync` runs `uv sync --all-groups`. It installs the package and the `dev` and `docs`
dependency groups into `.venv`.

## Run the checks

`make` runs the linters, the type checker and the tests:

```bash
make
```

It is the same as `make lint types test`. The targets run these commands:

| Target | Command |
| --- | --- |
| `make lint` | `uv run ruff format --check src tests` and `uv run ruff check src tests` |
| `make types` | `uv run mypy src` |
| `make test` | `uv run pytest` |
| `make coverage` | `uv run pytest --cov=backlog_mcp --cov-report=term-missing` |
| `make format` | `uv run ruff format src tests` and `uv run ruff check --fix src tests` |
| `make docs` | `make -C docs html` |
| `make clean` | Removes the tool caches, coverage data and `docs/_build` |

`make coverage` runs the full test suite and prints the lines that the tests do not cover.

## What CI runs

The `tests` workflow in `.github/workflows/tests.yml` runs on every push and pull request. Run
the same commands locally before you push.

The `test` job runs:

```bash
uv sync --all-groups
node --test tests/webui_client.mjs tests/webui_credentials.mjs tests/webui_agent_config.mjs
uv run ruff format --check src tests
uv run ruff check src tests
uv run mypy src
uv run pytest -v --cov=backlog_mcp --cov-report=term-missing
```

The `docs` job builds this site:

```bash
uv sync --all-groups
make -C docs html
```

`docs/Makefile` runs Sphinx with `-W`, so a warning fails the build: a broken link or a
malformed page. The site is written to `docs/_build/html`. `make docs` in the repository root
runs the same target. Give other Sphinx options with `SPHINXOPTS`, for example
`make -C docs html SPHINXOPTS=`.

On the `master` branch, the `publish` job deploys the site to GitHub Pages after both jobs
pass.

## Where the tests live

pytest collects tests from `tests/`, as set by `testpaths` in `pyproject.toml`.

The pages of this site and `README.md` hold no tests. `tests/test_docs.py` reads them and
checks that each `backlog` command, each option and each `BACKLOG_MCP_*` variable that they
name exists in the help of the command line. Run it after you change a page or an option:

```bash
uv run pytest tests/test_docs.py
```

pytest runs in the `asyncio_mode = "auto"` mode of pytest-asyncio, so an `async def` test
needs no marker.

The console tests in `tests/webui_*.mjs` use the Node.js test runner and need no browser.
`tests/webui_agent_config.mjs` calls `uv run python`, so run `make sync` first. The
scripts in `tests/browser/` drive a real browser with Playwright. CI does not run them.

## Test both database engines

Each test that needs a database runs once on SQLite and once on PostgreSQL. The `engine`
fixture gives the engine; `@pytest.mark.engine("sqlite")` limits a test to the named engines.
Tests of the SQLite engine itself live in `tests/db/sqlite/`.

For PostgreSQL, the tests use the server in `POSTGRES_URL`. Without it, they start a
`postgres:17-alpine` container through Docker, and they skip when Docker is not available.
Each test gets its own database, copied from a migrated template. CI sets `POSTGRES_URL`, so a
PostgreSQL failure fails CI.

To run only one engine, select its parameter:

```bash
uv run pytest -k sqlite
uv run pytest -k postgres
```

`scripts/pgbouncer_stand.sh` runs the PostgreSQL tests through PgBouncer in Docker. Give the
pool mode and `max_prepared_statements`; `POOL_SIZE` sets `default_pool_size` (default 5):

```bash
scripts/pgbouncer_stand.sh transaction 200
POOL_SIZE=10 scripts/pgbouncer_stand.sh session 0
```

The script sets `POSTGRES_POOLER_URL`. With it, the application connects through the pooler,
while the fixtures create and drop the test databases on the server itself.

## Run a local server

```bash
make serve
```

`make serve` runs `uv run backlog mcp --protocol=http --http-listen=127.0.0.1
--http-port=3009`. The server uses your default database. Open the console at
`http://127.0.0.1:3009/console`.

## Build the Docker image

```bash
make docker-build
```

The target builds the `Dockerfile` for `linux/amd64` and tags the image `backlog-mcp:local`.
Set `DOCKER_IMAGE` to use another tag:

```bash
make docker-build DOCKER_IMAGE=backlog-mcp:dev
```
