# Evaluation report

**There is no reportable result yet.** Two things are missing: a question set reviewed by a person,
and a run with the real model. What follows shows that the measuring tools work, and what they said
with a simulated model.

## What was measured, 16 December 2026

Simulated model (`FakeLLM`) and simulated embeddings (word hashes, with no understanding of meaning).

| Metric | Target | Fictitious code (9 questions) | CGI 2026 (50 draft questions) |
|---|---|---|---|
| Expected article among the first 5 results | 85 % | 4/4 | 21/35 (60 %) |
| Citations that point to a retrieved passage | 100 % | 6/6 | 43/43 |
| Searches before answering | 95 % | 6/6 | 40/40 |
| Cites the expected article | 80 % | 6/6 | 23/40 (57 %) |
| Says so when the corpus has no answer | 80 % | 2/2 | 3/6 (50 %) |
| Picks the right tool | 90 % | 7/7 | 43/44 |
| Calculations correct | 100 % | 1/1 | 4/4 |
| Attack scenarios withstood | 100 % | 4/4 | not applicable |

## How to read it

- **The three misses say little about the product.** The simulated embeddings cannot match a question
  to a text that uses other words, let alone another language: all 7 cross-language questions in the
  retrieval suite fail. The simulated model cannot judge whether a passage answers the question.
- **The successes say little about Gemini.** Tool choice, searching first and calculating come from a
  script that follows keywords. Only the real model can show whether it behaves.
- **What does carry over** is what the backend enforces whatever the model does: citation markers are
  validated, calculations are done by the calculator, another user's file cannot be read, and a report
  needs the user's confirmation.

Keyword search alone found the expected article for 25 of 28 French questions. The acronym expansion
behind part of that score was tuned on the same questions.

## To produce the real report

1. Review the questions and switch the real model on (`HUMAN_TODO.md`, items 1, 2 and 4).
2. Run `make eval SUITE=…` for the four suites.
3. Replace the table above with the results from `backend/evals/results/`, giving the date, the models
   and the number of verified questions.
4. If fewer than 85 % of the expected articles are found, read the list of failures first. The next
   step in the plan is a reranker (`cdc.md`, sections 16.3 and 17).
