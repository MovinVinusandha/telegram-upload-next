.PHONY: help clean lint format-check test coverage docs dist install
.DEFAULT_GOAL := help

help:
	@echo "Targets: clean lint format-check test coverage docs dist install"

clean:
	rm -rf build/ dist/ docs/_build/ .pytest_cache/ .ruff_cache/ .coverage htmlcov/
	find telegram_upload tests docs -type d -name '__pycache__' -prune -exec rm -rf {} +

lint:
	uv run ruff check .

format-check:
	uv run ruff format --check .

test:
	uv run pytest

coverage:
	uv run pytest --cov=telegram_upload --cov-report=term-missing --cov-report=html

docs:
	uv run --group docs sphinx-build -b html docs docs/_build/html

dist:
	uv build

install:
	uv sync --locked
