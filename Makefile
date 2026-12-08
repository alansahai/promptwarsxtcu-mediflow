.PHONY: install run test lint lint-js format typecheck quality check

install:
	python -m pip install -e ".[dev]"

run:
	python -m uvicorn --app-dir src mediflow.main:app --host 127.0.0.1 --port 8000

test:
	python -m pytest --cov

lint:
	python -m ruff check .
	python -m ruff format --check .

lint-js:
	npx --yes eslint src/mediflow/web/*.js

format:
	python -m ruff format .
	python -m ruff check --fix .

typecheck:
	python -m mypy src

quality:
	python scripts/check_function_length.py

check: lint lint-js typecheck quality test
