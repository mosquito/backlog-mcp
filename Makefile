.PHONY: all sync format lint types test coverage docs serve clean docker-build

DOCKER_IMAGE ?= backlog-mcp:local

all: lint types test

sync:
	uv sync --all-groups

format:
	uv run ruff format src tests
	uv run ruff check --fix src tests

lint:
	uv run ruff format --check src tests
	uv run ruff check src tests

types:
	uv run mypy src

test:
	uv run pytest

coverage:
	uv run pytest --cov=backlog_mcp --cov-report=term-missing

docs:
	uv run sphinx-build -W --keep-going -b html docs docs/_build

serve:
	uv run backlog mcp --protocol=http --http-listen=127.0.0.1 --http-port=3009

docker-build:
	docker build --platform linux/amd64 --tag "$(DOCKER_IMAGE)" .

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov docs/_build
	find . -name __pycache__ -type d -not -path './.venv/*' -prune -exec rm -rf {} +
