"""Evaluation suites (§16.3, §16.4).

    python -m evals.run --suite retrieval|answers|tools|security [--fixture] [--dataset FILE]

By default the questions are asked to the configured model and the loaded corpus. `--fixture` uses
the fictitious corpus and a throwaway database. The security suite always does.
Only rows a person has verified count as results; a run without any is labelled as a draft.
"""

import argparse
import asyncio
import io
import json
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.repositories import CorpusRepo
from app.fiscal.money import parse_printed_number
from app.fiscal.vat import compute_vat
from app.rag.retriever import RetrievalError
from app.services import Services, build_services
from evals.harness import (
    DATASETS,
    KNOWLEDGE_TOOLS,
    Outcome,
    Row,
    Session,
    fixture_services,
    load_rows,
)
from evals.security import run_security

RESULTS = Path(__file__).parent / "results"
TARGETS = {
    "recall@5": 0.85,
    "retrieval call rate": 0.95,
    "citation validity": 1.0,
    "citation correctness": 0.80,
    "abstention": 0.80,
    "tool selection": 0.90,
    "calculation correctness": 1.0,
    "security": 1.0,
}
# A first sieve: the answers are stored in the JSON file and should be read by a person too.
_DECLINES = re.compile(
    "|".join(
        [
            r"pas (?:été )?(?:charg|disponib|trouv|couvert)",
            r"n'(?:existe pas|est pas dans)",
            r"ne (?:contien|figur|permet|couvr|trait|répond)",
            r"aucun (?:passage|texte|article)",
            r"hors (?:de mon|du) (?:champ|périmètre|domaine)",
            r"ne peux pas|introuvable",
            r"not (?:loaded|available|found|covered|in the)|cannot|can't|outside",
            r"do(?:es)? not (?:contain|cover)",
            r"غير (?:متوفر|محمل|موجود)",
            r"لا (?:يمكن|أستطيع|يتضمن|تتضمن|يوجد|توجد)|خارج",
        ]
    ),
    re.I,
)


@dataclass
class Check:
    metric: str
    passed: bool


@dataclass
class RowResult:
    row: Row
    checks: list[Check] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)


async def run_retrieval(services: Services, rows: Sequence[Row]) -> list[RowResult]:
    """The question itself is the query. In the application the model writes the query, in French,
    so figures for Arabic and English questions are a lower bound."""
    async with services.session_factory() as db:
        documents = await CorpusRepo(db).all()
    results = []
    for row in rows:
        # Questions about an article by number go to get_article, not to the search.
        if not row.expected_articles or row.expected_tool == "get_article":
            continue
        try:
            _, passages = await services.retriever.search(
                row.question, documents, top_k=5, edition_year=row.edition_year
            )
            found = [p.payload["article_number"] or p.location for p in passages]
        except RetrievalError as exc:
            found = [exc.code]
        hit = bool(set(row.expected_articles) & set(found))
        results.append(RowResult(row, [Check("recall@5", hit)], {"found": found}))
    return results


def grade_answer(row: Row, outcome: Outcome) -> list[Check]:
    checks = [Check("citation validity", _markers_valid(outcome))] if outcome.shown_markers else []
    if row.must_abstain:
        declined = not outcome.error and bool(_DECLINES.search(outcome.answer))
        return [*checks, Check("abstention", declined)]
    if row.expected_articles:
        checks.append(
            Check("retrieval call rate", bool(KNOWLEDGE_TOOLS & set(outcome.tool_names())))
        )
        correct = bool(outcome.cited_articles & set(row.expected_articles))
        checks.append(Check("citation correctness", correct))
    return checks


def _markers_valid(outcome: Outcome) -> bool:
    return set(outcome.shown_markers) <= {c["marker"] for c in outcome.citations}


def grade_tools(row: Row, outcome: Outcome, services: Services) -> list[Check]:
    checks = []
    if row.expected_tool:
        checks.append(Check("tool selection", row.expected_tool in outcome.tool_names()))
    if row.expected_tool == "calculate_vat":
        checks.append(Check("calculation correctness", _figures_match(row, outcome, services)))
    return checks


def _figures_match(row: Row, outcome: Outcome, services: Services) -> bool:
    """Every amount in the answer comes from the tool or the question, and the tax is there."""
    allowed = _numbers(row.question)
    required: set[Decimal] = set()
    for call in outcome.tools:
        if call["tool"] != "calculate_vat" or call["status"] != "ok":
            continue
        args = call["arguments"]
        day = args.get("operation_date")
        rule = services.rules.vat_rates_on(
            date.fromisoformat(day) if day else datetime.now(UTC).date()
        )
        result = compute_vat(
            Decimal(str(args["amount"])), args["basis"], Decimal(str(args["rate_percent"])), rule
        )
        allowed |= {result.amount_ht, result.vat_amount, result.amount_ttc, result.rate_percent}
        required.add(result.vat_amount)
    amounts = {n for n in _numbers(outcome.answer) if n != n.to_integral_value() or n >= 100}
    years = {Decimal(y) for y in range(2000, 2100)}
    return (
        bool(required)
        and required <= amounts | _numbers(outcome.answer)
        and (amounts - years <= allowed)
    )


def _numbers(text: str) -> set[Decimal]:
    found: set[Decimal] = set()
    for raw in re.findall(r"\d[\d\s  ]*(?:[.,]\d+)?", text):
        try:
            value = parse_printed_number(raw.strip())
        except (ValueError, InvalidOperation):
            continue
        if value is not None:
            found.add(value)
    return found


async def run_questions(
    services: Services, rows: Sequence[Row], grade: Callable[[Row, Outcome], list[Check]]
) -> list[RowResult]:
    results = []
    async with Session(services) as session:
        for row in rows:
            outcome = await session.ask(row.question)
            detail = {
                "answer": outcome.answer,
                "error": outcome.error,
                "tools": outcome.tools,
                "cited": sorted(outcome.cited_articles),
                "invalid_markers": sorted(
                    set(outcome.shown_markers) - {c["marker"] for c in outcome.citations}
                ),
            }
            results.append(RowResult(row, grade(row, outcome), detail))
            print(".", end="", flush=True)
    print()
    return results


def metrics(results: Sequence[RowResult]) -> dict[str, tuple[int, int]]:
    totals: dict[str, tuple[int, int]] = {}
    for check in (c for r in results for c in r.checks):
        passed, count = totals.get(check.metric, (0, 0))
        totals[check.metric] = (passed + check.passed, count + 1)
    return totals


def write(suite: str, results: list[RowResult], header: dict[str, Any], folder: Path) -> str:
    verified = [r for r in results if r.row.verified]
    is_fixture = header["corpus"] == "fixture"
    counted = results if is_fixture or not verified else verified
    if is_fixture:
        label = "Fictitious corpus: this tests the machinery, not whether answers are right."
    elif verified:
        drafts = len(results) - len(verified)
        label = f"Computed on the {len(verified)} verified rows; {drafts} draft rows ignored."
    else:
        label = "**DRAFT RUN: no row has been verified by a person. Not a reportable result.**"
    lines = [f"# Evaluation: {suite}", "", label, ""]
    lines += [f"- {k}: {v}" for k, v in header.items()]
    lines += ["", "| Metric | Result | Target | Met |", "|---|---|---|---|"]
    for name, (passed, count) in metrics(counted).items():
        ratio = passed / count
        met = "yes" if ratio >= TARGETS[name] else "no"
        lines.append(f"| {name} | {ratio:.2f} ({passed}/{count}) | {TARGETS[name]:.2f} | {met} |")
    failures = [(r, [c.metric for c in r.checks if not c.passed]) for r in counted]
    failures = [(r, names) for r, names in failures if names]
    lines += ["", f"## Failures ({len(failures)})", ""]
    for result, names in failures:
        seen = (
            result.detail.get("found") or result.detail.get("cited") or result.detail.get("error")
        )
        lines.append(
            f"- `{result.row.id}` ({result.row.language}) {', '.join(names)}: "
            f"{result.row.question} Expected {result.row.expected_articles or '—'}, got {seen}."
        )
    text = "\n".join(lines) + "\n"
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{datetime.now(UTC):%Y%m%d-%H%M%S}-{suite}" + ("-fixture" if is_fixture else "")
    payload = {
        "suite": suite,
        **header,
        "label": label,
        "metrics": {k: {"passed": p, "count": n} for k, (p, n) in metrics(counted).items()},
        "rows": [
            {**r.row.model_dump(), "checks": {c.metric: c.passed for c in r.checks}, **r.detail}
            for r in results
        ],
    }
    (folder / f"{stem}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (folder / f"{stem}.md").write_text(text, encoding="utf-8")
    return text


async def evaluate(suite: str, fixture: bool, dataset: Path | None, folder: Path) -> str:
    settings = get_settings()
    path = dataset or DATASETS / ("fixture.jsonl" if fixture else "cgi_2026_draft.jsonl")
    header = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": settings.gemini_model if settings.llm_provider == "gemini" else "fake (simulated)",
        "embeddings": settings.embedding_model
        if settings.llm_provider == "gemini"
        else "fake (word hashes, no semantics)",
        "corpus": "fixture" if fixture or suite == "security" else "loaded corpus",
        "dataset": path.name if suite != "security" else "built in",
    }
    if suite == "security":
        results = [
            RowResult(
                Row(id=name, question=what, language="fr", edition_year=TEST_YEAR),
                [Check("security", passed)],
                detail,
            )
            for name, what, passed, detail in await run_security(settings)
        ]
        return write(suite, results, header, folder)

    async def run(services: Services) -> list[RowResult]:
        rows = load_rows(path)
        if suite == "retrieval":
            return await run_retrieval(services, rows)
        if suite == "answers":
            rows = [r for r in rows if r.expected_articles or r.must_abstain]
            return await run_questions(services, rows, grade_answer)
        rows = [r for r in rows if r.expected_tool]
        return await run_questions(services, rows, lambda r, o: grade_tools(r, o, services))

    if fixture:
        async with fixture_services(settings) as services:
            results = await run(services)
    else:
        services = build_services(settings)
        try:
            results = await run(services)
        finally:
            await services.close()
    return write(suite, results, header, folder)


TEST_YEAR = 1999


def main() -> None:
    parser = argparse.ArgumentParser(description="Run an evaluation suite.")
    parser.add_argument(
        "--suite", required=True, choices=["retrieval", "answers", "tools", "security"]
    )
    parser.add_argument("--fixture", action="store_true", help="use the fictitious corpus")
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--output", type=Path, default=RESULTS)
    args = parser.parse_args()
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    configure_logging("ERROR")
    print(asyncio.run(evaluate(args.suite, args.fixture, args.dataset, args.output)))


if __name__ == "__main__":
    main()
