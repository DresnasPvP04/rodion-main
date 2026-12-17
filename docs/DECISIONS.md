# Decisions

The choices in section 2 of `cdc.md` were followed. This page records what was changed, clarified or
added, and why.

## Differences from the specification

| Choice | Reason |
|---|---|
| Nothing is committed | The repository will be created by its owner. |
| Railway is described in `.railway/railway.ts`, not `railway.toml` | `railway.toml` is deprecated: new services cannot opt in, and existing files stop being read on 2027-01-01. |
| PDF reports use `fpdf2` with `uharfbuzz`, not WeasyPrint | No system libraries to install, on Windows or in the image, and Arabic is still shaped correctly. |
| A `daily_usage` table was added | The daily limit has to survive restarts and the deletion of conversations. |
| The `message_end` event also carries the final text | Citations are validated at the end of an answer; invalid markers must disappear from what was streamed. |
| TypeScript 6.0, not 7 | `typescript-eslint` does not support 7 yet. |
| Local ports are 5442 and 6343 | The usual ones are often taken. |
| Deleting a conversation also deletes the invoices and reports that appear in no other conversation | The specification (section 10) deletes only messages and tool records. The interface has no list of files, so those files stayed stored, and downloadable by their address, with no way left to delete them. |
| Each account has a storage limit (`USER_STORAGE_MB`, 200 by default) | Not in the specification. Without it, one invited account could fill the bucket ten megabytes at a time. |
| Deleting a conversation stops the answer being written in it | Otherwise that answer could still create a report after the deletion. |
| Scanned pages of an official document are never sent to the model on their own | The specification (section 2) makes model transcription the fallback for scanned pages. The owner turned that off (2026-12-16): one request a page exhausts a free-tier key and costs tokens on a paid one. Ingestion reads the text of the PDF only, refuses a document that has scanned pages, and names them in the report. `--skip-scanned-pages` indexes the rest; `--transcribe-pages 12,40-42` still has the model read the pages named. |
| Ingestion keeps the vectors it computed in a file (`EMBEDDING_CACHE_PATH`) | Not in the specification. A document is embedded whole before it is indexed, so a run stopped by a quota lost everything it had paid for. With the file, the same command continues where it stopped, and ingesting a corrected document embeds only the passages that changed. |

## Model and search

| Choice | Reason |
|---|---|
| `gemini-3.8-flash` | The stable Flash model in December 2026. Set by `GEMINI_MODEL`; check it before deploying. |
| On the free tier, `.env` uses `gemini-3.5-flash-lite` | The free tier allows about 20 requests a day per model, and 3.8 Flash was often overloaded. A local setting only. |
| A rate limit waits as long as the API asks, up to 65 seconds | The free tier allows 100 embeddings a minute; ingestion would fail otherwise. A longer wait means a daily quota, reported as such. |
| `generate_content`, not the newer Interactions API | Still fully supported by the SDK, and the conversation stays in our database. |
| `gemini-embedding-2`, 1536 dimensions | Current model. Changing model or size means ingesting again. |
| RRF with k = 60 | The usual constant, set explicitly because Qdrant's own default is 2. |
| Acronyms are expanded in search queries (TVA, IS, IR…) | The code writes the full name in its articles and the acronym in its annexes, so annexes ranked first. Keyword search alone went from 22 to 25 of 28 draft French questions. It was tuned on those same questions, so treat the gain with caution. |
| A document type `law` was added | The specification lists the tax code, finance laws, circulars and decrees. Law 9-88 on accounting obligations is none of them. |
| A text that is not the tax code takes the edition year of the code it is read with (law 9-88: 2026) | Search is filtered by edition and defaults to the latest edition of the code (specification, section 7.5). Loaded under its own year, 1992, the law would never be searched. The year therefore means "the state of the texts consulted", not the date of the text. Citations of the law read "édition 2026", which is not ideal. |
| Plain article headings are read when no heading of the document is bold | The copy of law 9-88 writes "Article 5 : " at the start of a paragraph, the text following on the same line, where the CGI prints a bold heading with a title. Such articles have no title. The CGI parses exactly as before (856 passages compared one by one). |
| Annex passages carry no article number | Annexes contain decrees with their own "Article 1", which must not be cited as articles of the code. |
| No reranker | Retrieval has not yet been measured with the real embeddings. |

## Fiscal rules and safety

| Choice | Reason |
|---|---|
| Unverified rules are refused in production | `ALLOW_UNVERIFIED_RULES` exists to override this, and is deliberately absent from the Railway file. |
| No default VAT rate | The model must obtain the rate from the user, the invoice or the code. |
| VAT is rounded on each line, then summed | Default convention; a question for the professor. |
| Confirmation before a report is enforced by the backend | A document could contain instructions addressed to the model. The model cannot confirm by itself. |
| Identifier formats are not checked | No verified source. |
| I downloaded the CGI myself | It was on the Ministry's public website. A person must still confirm the edition. |

## Operation

| Choice | Reason |
|---|---|
| One API instance | Login throttling and the "one answer at a time" guard are in memory. |
| `app/serve.py` starts the server | Railway's private network may be IPv6 only, and `uvicorn --host ::` does not listen on IPv4. This listens on both. |
| `X-Forwarded-For` is not trusted; `CLIENT_IP_HEADER` names the header to read | Any caller can write `X-Forwarded-For`. While it was trusted, a different invented address on each request got past the sign-in and invitation-code throttles (measured: 60 wrong codes, none refused). Empty, the setting means "use the address of the connection", which is right locally. On Railway it is `X-Real-IP`: Railway's staff say the edge overwrites it, but this is not in their reference documentation, so the runbook has a check to run after the first deployment. |
| The API answers 503, not 500, when PostgreSQL, Qdrant or the file storage cannot be reached | So that an outage is not mistaken for a bug, and the interface can say "try again". |
| The token is kept in the browser's local storage | As specified (section 13). The content security policy forbids inline scripts to limit the exposure. |
| The first deployment (2026-12-16) was made by hand in the Railway dashboard; `.railway/railway.ts` was not applied | The owner's choice: they work in the dashboard and wanted to add one piece at a time. The file stays as the list of settings and variables (`docs/RUNBOOK.md`). |
| Production started on the free-tier Gemini key with `gemini-3.5-flash-lite`, and with `vat.yaml` unverified | The owner's choice, to see the application online before paying. Consequences: about twenty questions a day for everyone together, calculations refused, and Google may use what is sent on the free tier, so no real invoice should be uploaded until a paid key is set. |
