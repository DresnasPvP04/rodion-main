# Works with GNU make on Linux, macOS and Windows (Git Bash or cmd).
CGI := --doc-id CGI_2026 --edition-year 2026 --doc-type tax_code --title "Code Général des Impôts" \
	--source-url https://www.finances.gov.ma/Publication/dgi/2025/CGI-2026-FR.pdf --effective-from 2026-01-01
SUITE ?= retrieval
UV := uv run --directory backend

.PHONY: help dev up down logs install test live lint format migrate ingest samples eval e2e smoke

help: ## Show this list
	@uv run --no-project python -c "import re;[print(f'{m[1]:15}{m[2]}') for m in re.finditer(r'(?m)^([a-z0-9-]+):.*?## (.*)',open('Makefile',encoding='utf-8').read())]"

dev: .env ## Build and start everything: http://localhost:8080
	docker compose up --build

up: .env ## Same, in the background
	docker compose up --build --detach --wait

down: ## Stop everything (data is kept)
	docker compose down

logs: ## Follow the API logs
	docker compose logs -f api

.env:
	uv run --no-project python -c "import shutil; shutil.copy('.env.example', '.env')"

install: ## Install the dependencies for work outside Docker
	uv sync --directory backend
	npm --prefix frontend ci

test: ## Backend and frontend tests (no network, no Docker)
	$(UV) pytest
	npm --prefix frontend test

live: export RUN_LIVE_TESTS := 1
live: ## Tests against the real Gemini API, with the key from .env
	$(UV) --env-file ../.env pytest tests/live

lint: ## Linters, formatters and type checkers
	$(UV) ruff check .
	$(UV) ruff format --check .
	$(UV) pyright
	npm --prefix frontend run lint

format: ## Reformat the code
	$(UV) ruff check --fix .
	$(UV) ruff format .
	npm --prefix frontend run format

migrate: ## Apply database migrations from the host
	$(UV) alembic upgrade head

ingest: ## Ingest corpus/CGI-2026-FR.pdf (the api container must be running)
	docker compose exec -T api python -m app.cli.ingest //corpus/CGI-2026-FR.pdf $(CGI)

samples: ## Write synthetic invoices and a fictitious code to samples/
	$(UV) python -m app.cli.make_fixtures ../samples

eval: ## Run an evaluation suite: make eval SUITE=retrieval|answers|tools|security
	$(UV) python -m evals.run --suite $(SUITE)

e2e: samples ## Browser tests against the running application
	npm --prefix frontend run e2e
