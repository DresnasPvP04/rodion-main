# Fiscal AI Assistant

An assistant for Moroccan tax law. It answers from the official texts and shows the passage behind
each statement, computes VAT with a deterministic calculator, reads invoices and checks them, and
produces PDF reports. Built from the specification in [`cdc.md`](cdc.md).

**Start with [`docs/HUMAN_TODO.md`](docs/HUMAN_TODO.md)**: what only a person can supply or verify.

## Run it

You need Docker, [uv](https://docs.astral.sh/uv/) and GNU make. No account or key is required: by
default a simulated model answers by restating what the tools found.

```bash
make up        # builds and starts everything; creates .env from .env.example
```

Open <http://localhost:8080> and create an account with the invitation code `dev-invite`.

To load the tax code, put the official PDF in `corpus/` (see [`corpus/README.md`](corpus/README.md)):

```bash
make ingest    # about 30 seconds; prints the parse report
make samples   # synthetic invoices to try, in samples/
```

Then ask « Que dit l'article 145 du CGI ? », « Calcule la TVA sur 1 000 DH HT au taux de 20 % », or
attach `samples/facture-total-faux.pdf`, confirm, and ask for the PDF report.

### With the real model

In `.env`, set `LLM_PROVIDER=gemini` and `GEMINI_API_KEY=…` (a **paid-tier** key), then:

```bash
make up
make ingest    # again: the embeddings change with the provider
```

### Without make

`cp .env.example .env`, `docker compose up --build`, and the commands shown in the `Makefile`.

### Ports

| | |
|---|---|
| 8080 | web |
| 8000 | API (`/docs` in development) |
| 5442 | PostgreSQL |
| 6343 | Qdrant |

## Develop

Needs Node 22 or later as well.

```bash
make install                        # dependencies on the host
docker compose up -d postgres qdrant
make migrate
cd backend && uv run uvicorn app.main:create_app --factory --reload
cd frontend && npm run dev          # http://localhost:5173
```

| Command | |
|---|---|
| `make test` | backend and frontend tests; no network, no Docker |
| `make live` | tests against the real Gemini API |
| `make lint` | ruff, pyright, tsc, eslint, prettier |
| `make e2e` | browser tests against the running application (first: `npx --prefix frontend playwright install chromium`) |
| `make eval SUITE=retrieval` | also `answers`, `tools`, `security`; writes to `backend/evals/results/` |

Tests against real servers: create a database `fiscal_test`, then set `TEST_DATABASE_URL` and
`QDRANT_TEST_URL` (as in `.github/workflows/ci.yml`). Tests against the real
Gemini API, with the key from `.env`: `make live`.

## Find your way

```text
backend/app/agent/     the bounded tool loop, system prompt, citations, streaming
backend/app/tools/     the five tools the model can call
backend/app/fiscal/    VAT calculator, invoice checks, rules/vat.yaml (rates, with their source)
backend/app/rag/       PDF parsing, chunking, hybrid search
backend/app/cli/       ingest, reindex, create_user, make_fixtures, smoke
backend/evals/         datasets and evaluation suites
frontend/src/          the interface; all its text is in i18n/fr.ts
.railway/              production environment
docs/                  HUMAN_TODO, DECISIONS, RUNBOOK, EVAL_REPORT, parse report of the CGI,
                       FOR_FABLE (handover for an AI agent taking over the code)
```
