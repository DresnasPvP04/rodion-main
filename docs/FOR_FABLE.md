# Handover for Fable

You are taking over a working application from another agent (Claude Opus 5.5), which built it from
`cdc.md` in December 2026. This page gives you the state of things, the rules to keep, how the code
fits together, and the traps already found. It was written on 16 December 2026: check anything that
may have moved since.

## In one minute

**What it is.** An assistant for Moroccan tax law. It answers from the Code Général des Impôts (CGI)
2026 with clickable citations, computes VAT with a deterministic calculator, reads invoices and
checks them, and produces PDF reports. The interface is in French; questions can be in French,
Arabic or English.

**Where it stands.** Milestones M0 to M6 are built, and everything that can be checked without a
Gemini key or a Railway account has been. Since 16 December 2026 the app runs locally in Docker on
the **real Gemini API with a free-tier key**: the five live tests pass, the CGI is indexed with real
embeddings, and a first legal question was answered with valid citations. See
[Free-tier limits](#free-tier-limits).

**What has never happened:**

- an evaluation run with the real model: the free tier's daily quota is too small for it;
- a `railway config plan`: the owner deployed by hand on 2026-12-16 (see
  [State of production](#state-of-production));
- a look at the GitHub Actions workflow: the repository exists since 2026-12-16, but nobody has
  checked whether the workflow ran or passed;
- a human review of the VAT rates, the evaluation questions or the parsed text.

**The most likely next task** is switching on the real model and fixing what real answers reveal. See
[What to do next](#what-to-do-next).

## Read in this order

1. This page.
2. `cdc.md`: the specification. Section 0 has the working rules, section 2 the settled decisions.
   Comments such as `(§5.1)` in the code refer to it.
3. `docs/HUMAN_TODO.md`: what is blocked on a person.
4. `docs/DECISIONS.md`: what differs from the specification, and why.
5. When needed: `README.md` (commands), `docs/RUNBOOK.md` (deployment), `docs/EVAL_REPORT.md`.

## Rules to keep

From the specification or the owner. They are not preferences.

- **Never invent fiscal content**: no rate, threshold, article number or legal text from memory, in
  code, tests, prompts, fixtures or evaluation data. It comes from the ingested corpus or from a
  verified rules file. Test data must be obviously fake ("Article 9001 — texte de test", a 12.5 % rate).
- **Only a person sets `verified: true`**, in `vat.yaml` or in the evaluation datasets. Not you, not a script.
- **Never present draft results as results.** Every score so far is a draft.
- The decisions in section 2 of `cdc.md` are settled. If a check cannot be met with one, change it
  and record the reason in `docs/DECISIONS.md`.
- Do not create the Git repository or commit unless asked: the owner will do it.
- Build only what is needed: no worker, Redis, reranker or admin screen until the plan calls for it.
- Money is `Decimal`, never `float`. Logs never contain questions, answers or file contents.
- Never put a key in the repository or ask for it in the chat: the owner writes it in `.env`.
- On this machine, leave containers that are not called `fiscal-ai-…` alone. They belong to other projects.

## Run and check

Windows 11, Docker Desktop, uv, GNU make, Node 26. Run everything from the root.

| Command | What it does | Last result |
|---|---|---|
| `make up` | Builds and starts everything: <http://localhost:8080>, invitation code `dev-invite` | healthy |
| `make ingest` | Loads `corpus/CGI-2026-FR.pdf` | 372 articles, 856 chunks |
| The ingest command, for law 9-88 (see `docs/DECISIONS.md` for its type and year) | Loads the second document | 26 articles, 28 chunks |
| `make test` | Backend and frontend tests, offline | 259 passed and 18 skipped; 19 passed (the backend figure is from 2026-12-16) |
| same, on real PostgreSQL and Qdrant | See the variables below | 260 passed, 5 skipped (the live tests) at the last run, before twelve tests were added |
| `make lint` | ruff, pyright, tsc, eslint, prettier | clean |
| `make e2e` | Playwright against the running app | 9 passed |
| `make eval SUITE=…` | `retrieval`, `answers`, `tools`, `security` | drafts only |
| `make live` | Real Gemini API, key read from `.env` | 5 passed (uses about 8 text requests) |

The full backend suite, from `backend/` in Git Bash. The database `fiscal_test` already exists in the
local container:

```bash
TEST_DATABASE_URL=postgresql+asyncpg://fiscal:fiscal@127.0.0.1:5442/fiscal_test \
QDRANT_TEST_URL=http://127.0.0.1:6343 uv run pytest
```

Local ports: web 8080, API 8000, PostgreSQL **5442**, Qdrant **6343**.

## How a question is answered

```text
POST /conversations/{id}/messages           api/conversations.py
  → quota, file ownership, history          agent/turn.py, agent/history.py
  → bounded loop, 6 iterations at most      agent/loop.py
       Gemini or FakeLLM streams text       llm/gemini.py, llm/fake.py
       tool calls are validated and run     agent/registry.py, agent/dispatcher.py, tools/
  → citation markers are validated          agent/citations.py
  → message stored, `message_end` sent      agent/turn.py
```

Server-sent events, typed in `frontend/src/types/api.ts`: `message_start`, `delta`, `tool_start`,
`tool_end`, `sources`, `message_end`, `error`. The text in `message_end` replaces what was streamed,
because invalid citation markers have been removed from it.

**The five tools**

| Tool | Role |
|---|---|
| `search_fiscal_law` | Hybrid search: dense vectors and BM25 in Qdrant, fused with RRF |
| `get_article` | Exact article, with the closest numbers suggested when it does not exist |
| `calculate_vat` | Deterministic, needs a rule covering the date, never assumes a rate |
| `extract_invoice_data` | Gemini reads the file into a schema, then Python checks it |
| `generate_vat_report` | PDF, only from data the user has confirmed |

**What the backend guarantees whatever the model does.** Keep these when changing prompts or tools:

- a citation always points to a passage that was actually retrieved;
- the model cannot pass a user's identity: ownership comes from the context, not from arguments;
- a report from an invoice requires a confirmation by the user in a later turn;
- unverified rules are refused when `ENV=production`.

## Where things are

| Path | Content |
|---|---|
| `backend/app/services.py` | Builds and wires everything; the best entry point into the code |
| `backend/app/agent/prompts.py` | System prompt. **Written without ever seeing a real answer.** |
| `backend/app/tools/` | The tools; the descriptions the model reads are here |
| `backend/app/fiscal/` | Calculator, invoice checks, `rules/vat.yaml` |
| `backend/app/rag/ingest/` | PDF → lines (`extract`) → articles (`structure`) → chunks (`chunk`) → index (`pipeline`) |
| `backend/app/rag/retriever.py` | Search, exact lookup, acronym expansion |
| `backend/app/llm/` | The `LLMClient` protocol and its two implementations |
| `backend/app/fixtures.py` | Generates the fictitious code and synthetic invoices |
| `backend/evals/` | Datasets (`cgi_2026_draft.jsonl`: 50 rows, none verified) and suites |
| `backend/tests/integration/test_robustness.py` | Hostile input and failing dependencies: every case was once a 500, a hang or a leak |
| `frontend/src/hooks/` | Chat state (`turn.ts` is the event reducer) and session |
| `frontend/src/i18n/fr.ts` | All the interface text |
| `frontend/src/index.css` | Design tokens and the layout rules (see "Frontend layout" below) |
| `.railway/railway.ts` | Production environment |

## Frontend layout

The frontend was reviewed screen by screen on 16 December 2026. The rules that keep it right:

- **The page itself never scrolls.** `body` has `overflow: hidden` and each screen fills the window
  (`100dvh`). Only areas with the `.scroll-area` class scroll: the conversation, the conversation
  list, the source panel, the sign-in page.
- **`.scroll-area` is `position: relative` on purpose.** Visually hidden text (`sr-only`) is
  absolutely positioned; without a positioned ancestor it escaped the conversation and made the
  whole document as tall as the conversation. That was the "scroll out of the layout" bug.
- **Never call `scrollIntoView`.** It scrolls every ancestor that can scroll. `Thread.tsx` sets the
  `scrollTop` of its own scroller, follows the answer only when the reader is near the end, and
  shows a button to go back to the end otherwise.
- The source panel stands beside the conversation from 1280 px (`xl`); below that it slides over
  it. The conversation list is a drawer below 768 px (`md`); Escape closes both.
- Anything that can be wider than the column (tables, code, invoice lines) scrolls inside its own
  box; long words wrap (`overflow-wrap: anywhere`).
- **Chat page** (owner's requests, 2026-12-17):
  - The conversation list is white, like the page. On a wide screen it can be put away (button
    in its header, and one in the page header to bring it back) and its edge can be dragged
    between 220 and 520 px, or moved with the arrow keys; double-click gives the default back.
    Both choices are kept in the browser (`hooks/useStored.ts`, keys `fiscal.sidebar.*`). The
    width goes through a CSS variable set on the element, never a `style` attribute (the content
    security policy), and the fixed drawer width only applies below `md`.
  - On an empty conversation the composer is in the middle of the page, under the greeting and
    above the suggestions; once a message is sent it is at the bottom. It is **one** `Composer`
    element in both layouts (the second child of `main` in `ChatPage.tsx`): if it were mounted
    twice, a picked suggestion would be typed again after sending. `e2e/app.spec.ts` checks it.
  - Colours with a meaning on icons: sign-out and delete are red, "useful" is green and "to
    correct" red once chosen, the copy button turns green when the text is copied.
- The server only stores that an answer failed. `useChat` keeps the reason by message id until the
  page is reloaded, and the last failed answer offers "Reposer la question".
- The server stores the question and an empty "stopped" answer as soon as a turn starts. While a
  turn runs, `storedBefore` (`hooks/turn.ts`) leaves them out of the stored messages, or a refresh
  in the middle of an answer (the window is shown again) would show the question twice.
- **Logo and colours.** The logo is `frontend/public/fisclogo6.svg` (four greys, `#0d0d0d` to
  `#767373`), shown with no background (`components/Logo.tsx`). On a dark ground use
  `<Logo tone="light">`, which shows `fisclogo6-light.svg`: the same drawing in the pale greys of
  the dark-mode favicon. The tab icon `public/favicon.svg` copies its shapes, and draws them in
  light greys on a dark browser theme: update both copies if the logo changes. Since
  16 December 2026 the interface is in greys only, at the owner's request ("get rid of the yellow
  colors and all"); the green, amber and red that mark success, warnings and errors were kept.
  Links are underlined because their colour no longer differs from the text (`index.css`).
- **Sign-in screen** (owner's request, 2026-12-17): a white card in the middle of the dark ground,
  the logo and name above it, and behind it a pattern made of the logo's bar
  (`public/auth-pattern.svg`, tilted and masked in `index.css`, classes `auth-ground` and
  `auth-pattern`). The pattern is in the style sheet because the content security policy forbids
  inline styles. The three selling points of the former side panel were removed with it.
- `e2e/app.spec.ts` has a test for the scroll rule ("only the conversation scrolls, never the
  page"); it was checked to fail when the bug is put back.

## What to do next

### 1. Switch on the real model

Once `.env` has `LLM_PROVIDER=gemini` and a `GEMINI_API_KEY`:

1. `make live`. These five tests cover text, the tool loop, invoice reading (PDF and scan) and
   embeddings. Fix what fails before going further.
2. `make up`, then `make ingest`: the vectors of the simulated model are useless to the real one.
3. Run the four evaluation suites, read the failures, then adjust the prompt and tool descriptions.

Watch for:

- **Rate limits on a free-tier key.** Ingestion embeds 856 chunks in batches of 50 with no pause
  between batches, and a call gives up after three retries (about 1, 2 and 4 seconds). It may hit a
  per-minute limit. If so, pace the batches in `rag/embedder.py` and honour the delay the API suggests.
  The evaluation suites may exhaust a daily quota.
- **The model answering without searching.** The target is a search in 95 % of cases; the fallback
  is in `cdc.md` §5.6.
- **Arabic and English questions.** The corpus is in French, so they depend entirely on the real
  embeddings. With the simulated ones, all seven in the retrieval suite fail, as expected.
- **Photographed invoices.** Only generated ones have ever been used.
- **Privacy.** On a free key, Google may use the content: synthetic invoices only.

### 2. If retrieval misses its target (85 % recall@5)

Read the failures first. Some expected articles may be wrong: I wrote them from article titles, and
nobody has reviewed them. Then, in order: chunking, the query sent by the model, and a reranker
(`cdc.md` §16.3 and §17).

### 3. If the owner wants a free local model

They asked about free options. The advice was the Gemini free tier for development, then a billed
key before real invoices. Ollama is installed on this machine (RTX 5070 Ti Laptop, 12 GB, 31 GB RAM)
but the app does not support it. It would need:

- a third implementation of `LLMClient`, with streaming, tool calls and reading images, and a local
  `Embedder`. The protocol uses `google.genai.types` for its messages, so they must be converted;
- invoices in PDF turned into images: local vision models do not read PDFs directly;
- new vector dimensions, so a new collection and a full ingestion;
- an entry in `docs/DECISIONS.md`: section 2 of the specification allows only two implementations.

It has not been requested. Ask before starting.

### 4. Deploy

Done by hand on 2026-12-16: see [State of production](#state-of-production) and the first sections
of `docs/RUNBOOK.md`. `.railway/railway.ts` has still never been applied; if it ever is, read the
first `railway config plan` closely, since it would now meet a project that already exists.

## Free-tier limits

Measured on the owner's key, 16 December 2026. They come from Google's error messages, not from a
published table, and may differ per model.

- **Text models: 20 requests per day per model** (seen on `gemini-3.7-flash`; `gemini-3.8-flash`
  ran out after about that many). One question costs 2 to 4 requests. Each model has its own quota.
- **Embeddings: 100 requests per minute**, one per text. Ingesting the CGI takes about ten minutes.
  The local stack keeps computed vectors in `/data/embedding-cache.sqlite` (`EMBEDDING_CACHE_PATH`):
  if a quota stops an ingestion, run the same command again and it continues. Whether the free
  tier also has a daily limit on embeddings is not known.
- **Scanned pages are not read.** Since 2026-12-16 ingestion never sends a page to the model unless
  it is named in `--transcribe-pages`. A document with scanned pages is refused unless
  `--skip-scanned-pages` is given (`docs/DECISIONS.md`).
- `gemini-3.8-flash` and others return 503 or 504 for minutes at a time.
- `.env` therefore uses `GEMINI_MODEL=gemini-3.5-flash-lite`, whose daily quota is unknown. Production
  and `.env.example` keep `gemini-3.8-flash`.
- The client waits the delay the API asks for when it is at most 65 seconds (`retry_wait` in
  `llm/gemini.py`). A longer delay means a daily quota: the user gets `llm_quota_exhausted`.
- **The four evaluation suites need roughly 300 text requests.** They cannot run on this key in a day.
  Do not start them without telling the owner: they would use up the day's quota.

## Draft scores, for comparison only

Simulated model and embeddings, unreviewed questions, real CGI:

| Metric | Result | Target |
|---|---|---|
| Expected article in the first 5 results | 21/35 (60 %) | 85 % |
| Valid citations | 43/43 | 100 % |
| Searches before answering | 40/40 | 95 % |
| Cites the expected article | 23/40 (57 %) | 80 % |
| Abstains when the corpus has no answer | 3/6 (50 %) | 80 % |
| Right tool | 43/44 | 90 % |
| Correct calculations | 4/4 | 100 % |

BM25 alone found the expected article for 25 of 28 French questions, but the acronym expansion was
tuned on those same questions.

## Traps already found

**This machine**

- Use `127.0.0.1`, not `localhost`, in commands and tests: Windows tries IPv6 first and each
  connection stalls.
- **GNU make on Windows damages accents in arguments.** It passes the UTF-8 bytes of the Makefile
  as if they were the ANSI code page, so `make ingest` stored the title "Code GÃ©nÃ©ral des
  ImpÃ´ts" and every citation showed it. `argument_text` (`cli/common.py`) now repairs the title
  and the file path, and the ingest command prints the title it will store. The stored copies were
  corrected in place on 2026-12-16 (document row, the 856 Qdrant payloads, three saved answers).
- Git Bash rewrites paths such as `/corpus/x.pdf` in arguments to Docker. The Makefile writes
  `//corpus`; elsewhere, set `MSYS_NO_PATHCONV=1`.
- Pass `-X utf8` to Python when printing French or Arabic.

**The PDF**

- The page number printed on a page is one higher than the page number in the file. We cite the file's.
- Annexes contain decrees with their own "Article 1". Their passages have no article number, on purpose.
- Footnote markers are glued to words and numbers. `_marker()` in `extract.py` removes them.
- Tables: a title merged across the whole width was silently lost until the last day (articles 252
  and 262). There are tests now. After any change to `extract.py`, ingest again and compare with
  `docs/parse-reports/CGI_2026.md`: 372 articles, no gap, 856 chunks.
- The PDF contains 26 invisible white dots, hence "700.DH" in a few tables. No digit is affected.

**The stack**

- `gemini-embedding-2` ignores `task_type`: the role goes in a text prefix, and each text needs its
  own `Content`. See `rag/embedder.py`.
- Gemini's response parts go back to it unmodified: they carry thought signatures. Do not rebuild them.
- `uvicorn --host ::` listens on IPv6 only. `app/serve.py` listens on both.
- Qdrant's RRF uses k = 2 by default; we set 60.
- The API releases its database connection before streaming (`api/deps.py`). Keep that, or a few slow
  answers will exhaust the pool.
- MuPDF is not thread-safe: `api/files.py` has a lock.
- `web` reads `VITE_API_URL` when it is **built**. Changing the variable needs a rebuild.
- TypeScript stays at 6.0 until `typescript-eslint` supports 7.
- The API must stay at one instance: login throttling and the "one answer at a time" guard are in memory.
- `railway.toml` is deprecated and stops being read on 2027-01-01. Do not add one.
- PostgreSQL refuses the character U+0000 in text and in JSONB, and SQLite does not: only the suite
  on real PostgreSQL shows it. `core/text.py` removes it (and lone surrogates) from requests
  (`Storable` in `api/schemas.py`), from what is stored (`SafeText`, `SafeJson` in `db/models.py`)
  and from streamed events. New text columns written by a model or read from a file should use
  `SafeText`.
- In `Annotated[str, StringConstraints(...), Storable]` the order matters: written last, `Storable`
  runs first. The other way round, the constraints silently stop applying.
- `X-Forwarded-For` is not trusted (`serve.py`). The address used for throttling comes from
  `CLIENT_IP_HEADER`, or from the connection when it is empty (`core/security.py`).
- FastAPI turns any failure to read a request body into its own 400. `BodySizeLimitMiddleware`
  replaces that answer when the cause was the size limit.
- A turn always ends its response (`TurnService._run` has a `finally`). Do not move the final
  `None` back into the normal path: a turn cancelled while storing its answer left the client
  waiting for ever.

**The simulated model**

- `FakeLLM` follows keywords and restates tool results. Good scores with it prove the plumbing, not
  the product, and bad ones prove little either.
- Its embeddings hash groups of three letters: similar spelling matches, similar meaning does not.

## Known gaps

- VAT reports cannot include lines that are exempt or at 0 %.
- `vat.yaml` covers 2026 onwards only.
- Identifier formats (ICE, IF, RC) and the list of mandatory mentions are not checked: no verified source.
- No password reset, no email verification.
- Nothing in the interface tells users that their files are sent to Google. Fix this before real use.
- A user can delete an invoice only by deleting the conversations that show it. There is no list
  of files in the interface.
- The storage limit per account is checked before the upload, without a lock: uploads sent at the
  same moment can exceed it by their own size.
- When a file appears in two conversations, the data read from it in the deleted one stays until
  the file itself is deleted.
- A search waits at most 30 seconds (the tool's limit), but a rate-limited embedding request may
  be asked to wait up to 65: the model is then told that the search is unavailable.
- Whether Railway really overwrites `X-Real-IP` has not been tested, although the app is now
  deployed. The runbook has the check (step 6); run it before inviting anyone.
- The obligations under law 09-08 have not been assessed.
- **`get_article` only knows the tax code.** "Article 22" always means the CGI's. The articles of
  another loaded text (law 9-88) are reached by `search_fiscal_law` only, and a user who asks for
  "l'article 22 de la loi 9-88" may be shown the CGI's article 22 if the model picks the wrong
  tool. The tool needs a document argument, and the prompt a list of the loaded texts.
- Citations of law 9-88 read "édition 2026" (`docs/DECISIONS.md`).
- Headings of parts and chapters are only read when bold. A document with plain headings would
  parse into articles (since 2026-12-16) but without its hierarchy.

## State of production

Deployed by the owner on 2026-12-16, by hand in the Railway dashboard, from the GitHub repository
`rodion` (branch `main`). Claude gave the settings and did not touch Railway, except for two
read-only calls to `/ready` and `/health`.

- Pieces: `Postgres`, `qdrant` (private, with a volume), the bucket `files`, the backend (service
  named `rodion`, not `api`) and `web`. Addresses are Railway's generated ones; no custom domain yet.
- `/ready` answered `ready` (PostgreSQL and Qdrant up). The owner reported the site working and both
  documents loaded: the CGI's report read 372 articles, 856 chunks, title with its accents; law
  9-88 was loaded with the same command (its report was not shown to Claude).
- It runs on the **free-tier** Gemini key with `gemini-3.5-flash-lite`: about twenty questions a day
  for all users together, and Google may use what is sent. `vat.yaml` is unverified, so
  calculations are refused there (`ENV=production`).
- Not done there: the check of runbook step 6, the smoke test, backups of the two volumes, an
  administrator account made with `create_user`, a custom domain.
- A first deployment of the backend failed its healthcheck; the owner fixed it without saying what
  the cause was.

## State of the machine

- The containers `fiscal-ai-{web,api,postgres,qdrant}-1` are running on Gemini, with the CGI and
  law 9-88 loaded using `gemini-embedding-2` vectors (884 passages).
- The local database holds test accounts (`smoke@example.com`, `admin@example.com`, `e2e-…`) and
  possibly accounts the owner created. Do not wipe it without asking.
- `backend/evals/results/` holds only draft runs from the build; the owner may delete them.
