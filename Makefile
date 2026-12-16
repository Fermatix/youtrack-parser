UV ?= uv

.PHONY: install format lint test check export export-no-attachments metadata organize group-by-project

install:
	$(UV) sync --extra dev

format:
	$(UV) run ruff format .

lint:
	$(UV) run ruff check .

test:
	$(UV) run pytest -q

check: lint test

export:
	$(UV) run --locked $(if $(wildcard .env),--env-file .env) youtrack-parser export --download-attachments

export-no-attachments:
	$(UV) run --locked $(if $(wildcard .env),--env-file .env) youtrack-parser export --no-download-attachments

metadata:
	$(UV) run --locked $(if $(wildcard .env),--env-file .env) youtrack-parser metadata

organize:
	$(UV) run --locked $(if $(wildcard .env),--env-file .env) youtrack-parser organize

group-by-project:
	$(UV) run --locked $(if $(wildcard .env),--env-file .env) youtrack-parser group-by-project
