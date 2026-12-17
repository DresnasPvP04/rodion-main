# What you need to do

The application is built and runs locally. Since 16 December 2026 it uses the real Gemini API with a
free-tier key (item 1 is done, within the limits noted there). It has never been deployed. This page lists what only a person can do, in order.
Choices made along the way are in [DECISIONS.md](DECISIONS.md).

## Before any demo

### 1. Get a Gemini key and switch the real model on

1. Create a key in Google AI Studio, in a project **with billing enabled**. On the free tier Google
   may use prompts and files to improve its products, and people may read them; on the paid tier
   it does not. For development with synthetic invoices only, a free-tier key also works: Google
   lists both models used here as free of charge, with limits per minute and per day.
2. In `.env`: `LLM_PROVIDER=gemini`, `GEMINI_API_KEY=…`
3. `make up`, then `make ingest` again: the search vectors change with the provider.
4. Run the live tests, which have never run: `make live`
5. Ask a few questions yourself, in French, Arabic and English.

**Done on 16 December 2026 with a free-tier key.** The free tier allows only about 20 requests a day
per text model, and one question costs 2 to 4. The app therefore uses `gemini-3.5-flash-lite` for now.
For the evaluation (item 4), a demo with several people, or real invoices, turn billing on and set
`GEMINI_MODEL=gemini-3.8-flash`.

Expect some adjustment here: the prompt, the tool descriptions and the extraction of photographed
invoices were written without ever seeing a real answer.

### 2. Confirm the edition of the tax code

I downloaded `corpus/CGI-2026-FR.pdf` from the Ministry of Finance
(<https://www.finances.gov.ma/Publication/dgi/2025/CGI-2026-FR.pdf>). Confirm that it is the edition
you want, and that no later text has amended it.

Then read about twenty articles in the application next to the PDF. A script compared 20 random
articles word for word and I compared a few pages with tables by eye, but nobody has read them. The
parse report is in [parse-reports/CGI_2026.md](parse-reports/CGI_2026.md).

### 3. Verify the VAT rates

Open `backend/app/fiscal/rules/vat.yaml` and compare it with article 99 (page 178 of the PDF file).
If it is right, set `verified: true`, `verified_by` and `verified_on`, then rebuild.

Until then, calculations carry a warning in development and are **refused in production**.
Invoice dates before 2026 have no rule, so their rates are not checked; add earlier periods if you
need them.

### 4. Review the evaluation questions

`backend/evals/datasets/cgi_2026_draft.jsonl` holds 50 questions that I wrote, with the article I
expect for each. For every row: is the question realistic, and is the expected article right and
sufficient? Correct it, then set `"verified": true`.

Then, with the Gemini key: `make eval SUITE=retrieval`, then `answers`, `tools` and `security`.
Only these runs can give results worth reporting ([EVAL_REPORT.md](EVAL_REPORT.md)).

### 4 bis. Check the copy of law 9-88

`corpus/Loi 9-88 relative aux obligations comptables des commerçants.pdf` was loaded on 2026-12-16
(26 articles, report in [parse-reports/LOI_9_88.md](parse-reports/LOI_9_88.md)). The parsing is
complete, but the file itself needs a person's eye:

- **Origin.** It does not look like the Bulletin officiel: no page headers, and wordings that look
  like copying errors ("les mesures dépenses" in article 1, "l'état les informations
  complémentaires" in article 9). The assistant quotes the file as it is. Replace it with an
  official copy if you have one, and give its address so that citations can link to it.
- **Is it up to date?** The file gives the text as amended by law 44-03 (2006). Nobody checked
  whether later texts amended it.
- **Article 19.** Its second paragraph, on the change of the closing date, opens page 6 and does
  not follow from the first. Compare with the official text: a passage may be missing.
- **The annexed tables are not in the file.** Articles 1, 2 and 21 refer to them.

## Before letting other people in

### 5. Say what a valid invoice requires

The application checks arithmetic, dates and whether the ICE and tax identifier were found. It does
**not** check the format of identifiers, nor the full list of mandatory mentions, because nobody has
confirmed those rules. Please supply: the mandatory mentions, the format of each identifier (ICE,
IF, RC…), and their source.

Also send a few invoices, **synthetic or anonymised**: so far it has only seen the ones it generates.

### 6. Personal data

Invoices contain personal data and are sent to Google for reading. Before real ones are used, have
someone qualified check the obligations under Moroccan law 09-08 (CNDP), including transfer abroad.
I have not assessed this. Nothing in the interface yet tells users that files go to Google.

### 7. Create the Git repository

```bash
git init -b main && git add . && git status
```

Check that `.env` and the PDF are absent from the list, then commit. `.github/workflows/ci.yml` runs
once the repository is on GitHub. I ran its commands locally, but the workflow itself has never run.

### 8. Deploy

You need a Railway account. Follow [RUNBOOK.md](RUNBOOK.md): it goes from an empty project to a
working site. `.railway/railway.ts` passes the type checker of Railway's package, but **has never
been applied**: read the first plan before accepting it. Do not skip the check in step 6 of the
runbook: it tells you whether the protection against password and invitation-code guessing works
behind Railway's proxy.

## Questions for the professor

The build assumes the right-hand column. A different answer may change the work.

| Question | Assumed |
|---|---|
| Which tasks? | Cited answers, article lookup, VAT calculation, invoice reading and checking, PDF report |
| Which country? | Morocco only |
| Which languages? | French interface and corpus; questions in French, Arabic or English |
| Which documents, and who validates the versions? | The current CGI, confirmed by you |
| Who are the users? | Accounting students and practitioners |
| What is the deliverable? | A deployed prototype with an evaluation report |
| How is VAT rounded? | Two decimals, half up, on each line |
| May real invoices be used? | No |

## Known limits

- A VAT report cannot include lines that are exempt or at 0 %: the calculator only accepts the
  rates in the rules file.
- The tax code is in French only. Arabic and English questions rely on Gemini to bridge the
  languages, which is untested.
- There is no password reset and no email verification. An administrator can create accounts, but
  no command resets a password.
- A few table cells show a stray dot ("700.DH"): the official PDF contains invisible dots there. No
  figure is affected.

## Clean-up on your machine

- Containers of the project are running: `make down` stops them and keeps the data.
- The local database contains test accounts (`smoke@example.com`, `admin@example.com`, `e2e-…`).
  To start again from nothing: `docker compose down -v`, `make up`, `make ingest`.
- `backend/evals/results/` contains my draft runs. Delete them when you have real ones.
