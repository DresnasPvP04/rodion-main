from pathlib import Path

import pytest

from evals import run
from evals.harness import DATASETS, Outcome, Row, load_rows


@pytest.fixture(autouse=True)
def use_test_settings(settings, monkeypatch):
    monkeypatch.setattr(run, "get_settings", lambda: settings)


@pytest.mark.parametrize("suite", ["retrieval", "answers", "tools", "security"])
async def test_suites_meet_their_targets_on_the_fixture(suite, tmp_path):
    text = await run.evaluate(suite, True, None, tmp_path)
    assert "Failures (0)" in text, text
    assert "Fictitious corpus" in text
    assert len(list(tmp_path.glob("*.json"))) == len(list(tmp_path.glob("*.md"))) == 1


def test_drafts_never_count_as_results(tmp_path: Path):
    def result(verified: bool, passed: bool) -> run.RowResult:
        row = Row(id=str(verified), question="q", language="fr", edition_year=1999,
                  verified=verified, verified_by="x" if verified else None)  # fmt: skip
        return run.RowResult(row, [run.Check("recall@5", passed)])

    header = {"corpus": "loaded corpus"}
    drafts = run.write("retrieval", [result(False, True)], header, tmp_path)
    assert "DRAFT RUN" in drafts
    mixed = run.write("retrieval", [result(False, True), result(True, False)], header, tmp_path)
    assert "0.00 (0/1)" in mixed
    assert "DRAFT" not in mixed


def test_shipped_datasets_are_drafts_with_known_shape():
    rows = load_rows(DATASETS / "cgi_2026_draft.jsonl")
    assert 30 <= len(rows) <= 60
    assert {r.language for r in rows} == {"fr", "ar", "en"}
    for row in rows:
        assert row.expected_articles or row.expected_tool or row.must_abstain


def test_grading(services):
    row = Row(id="1", question="TVA sur 100 DH HT à 50 % ?", language="fr", edition_year=1999,
              expected_tool="calculate_vat")  # fmt: skip
    call = {"tool": "calculate_vat", "status": "ok",
            "arguments": {"amount": 100, "basis": "HT", "rate_percent": 50}}  # fmt: skip

    def passes(answer: str) -> bool:
        outcome = Outcome(answer=answer, tools=[call])
        return all(c.passed for c in run.grade_tools(row, outcome, services))

    assert passes("TVA : 50,00 DH, soit 150,00 DH TTC.")
    assert not passes("TVA : 50,00 DH, soit 151,00 DH TTC.")
    assert not passes("La TVA est due.")
    invalid = Outcome(answer="x", shown_markers=["S1", "S9"], citations=[{"marker": "S1"}])
    assert [c.passed for c in run.grade_answer(row, invalid)] == [False]
