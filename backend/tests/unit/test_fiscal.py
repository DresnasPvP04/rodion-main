import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.fiscal.money import parse_printed_number, to_decimal
from app.fiscal.rules_loader import RULES_DIR, FiscalRules, RuleError, load_rules
from app.fiscal.vat import VatLine, compute_statement, compute_vat
from tests.conftest import dec, fake_rule


@pytest.mark.parametrize(
    ("amount", "basis", "rate", "ht", "vat", "ttc"),
    [
        ("100.00", "HT", "50", "100.00", "50.00", "150.00"),
        ("150.00", "TTC", "50", "100.00", "50.00", "150.00"),
        ("0", "HT", "50", "0.00", "0.00", "0.00"),
        # Rounding boundary: 0.04 × 12.5 % = 0.005 → up
        ("0.04", "HT", "12.5", "0.04", "0.01", "0.05"),
        # 0.20 × 12.5 % = 0.025 → 0.03 (half-even would give 0.02)
        ("0.20", "HT", "12.5", "0.20", "0.03", "0.23"),
        # Just under the boundary: 0.03 × 12.5 % = 0.00375 → 0.00
        ("0.03", "HT", "12.5", "0.03", "0.00", "0.03"),
        ("0.01", "TTC", "50", "0.01", "0.00", "0.01"),
        ("100.00", "TTC", "12.5", "88.89", "11.11", "100.00"),
        ("999999999.99", "HT", "50", "999999999.99", "500000000.00", "1499999999.99"),
    ],
)
def test_vat(amount, basis, rate, ht, vat, ttc, rule):
    result = compute_vat(dec(amount), basis, dec(rate), rule)
    assert (result.amount_ht, result.vat_amount, result.amount_ttc) == (dec(ht), dec(vat), dec(ttc))
    assert result.amount_ht + result.vat_amount == result.amount_ttc


@pytest.mark.parametrize(
    ("amount", "rate", "code"),
    [
        ("100", "51", "invalid_rate"),
        ("100", "0", "invalid_rate"),
        ("-1", "50", "invalid_amount"),
        ("1.005", "50", "invalid_amount"),
        ("1e13", "50", "invalid_amount"),
    ],
)
def test_vat_refuses(amount, rate, code, rule):
    with pytest.raises(RuleError) as error:
        compute_vat(dec(amount), "HT", dec(rate), rule)
    assert error.value.code == code


def test_statement_totals_are_the_sum_of_rounded_lines(rule):
    lines = [VatLine("a", dec("0.20"), dec("12.5"))] * 3 + [VatLine("b", dec("10"), dec("50"))]
    statement = compute_statement(lines, rule)
    assert statement.total_vat == dec("5.09")
    assert statement.total_ttc == statement.total_ht + statement.total_vat == dec("15.69")
    assert statement.by_rate == (
        (dec("50"), dec("10.00"), dec("5.00")),
        (dec("12.5"), dec("0.60"), dec("0.09")),
    )


def test_rule_selection_by_date():
    old = fake_rule(id="old", effective_from=date(2000, 1, 1), effective_to=date(2000, 12, 31))
    new = fake_rule(id="new", effective_from=date(2001, 1, 1))
    rules = FiscalRules((old, new), allow_unverified=False)
    assert rules.vat_rates_on(date(2000, 12, 31)).id == "old"
    assert rules.vat_rates_on(date(2001, 1, 1)).id == "new"
    with pytest.raises(RuleError) as error:
        rules.vat_rates_on(date(1999, 12, 31))
    assert error.value.code == "no_rule_for_date"


def test_unverified_rule_needs_permission():
    unverified = fake_rule(verified=False, verified_by=None, verified_on=None)
    assert FiscalRules((unverified,), True).vat_rates_on(date(2001, 1, 1)) is unverified
    with pytest.raises(RuleError) as error:
        FiscalRules((unverified,), False).vat_rates_on(date(2001, 1, 1))
    assert error.value.code == "rule_unverified"


def test_a_verified_rule_must_be_signed():
    with pytest.raises(ValueError, match="verified_by"):
        fake_rule(verified_by=None)


def test_unquoted_rates_are_refused():
    with pytest.raises(ValueError, match="quoted"):
        fake_rule(rates_percent=[12.5])


def test_shipped_rules_load_and_name_their_source():
    rules = load_rules(allow_unverified=True)
    assert rules.vat_rates
    for rule in rules.vat_rates:
        assert rule.source.page > 0
        assert all(isinstance(r, Decimal) for r in rule.rates_percent)


def test_no_binary_numbers_in_fiscal_code():
    for path in RULES_DIR.parent.glob("*.py"):
        assert not re.search(r"\bfloat\b|\bround\(", path.read_text(encoding="utf-8")), path
    assert Path(RULES_DIR / "vat.yaml").exists()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1234.50", "1234.50"),
        ("1 234,50", "1234.50"),
        ("1 234,50 DH", "1234.50"),
        ("1.234,50", "1234.50"),
        ("1,234.50", "1234.50"),
        ("12.345.678,90", "12345678.90"),
        ("0.125", "0.125"),
        ("-15,00", "-15.00"),
        ("20%", "20"),
        ("1.234", None),  # a thousand, or one and a bit?
        ("1,234", None),
        ("12,34.5", None),
        ("abc", None),
        ("", None),
    ],
)
def test_printed_numbers(text, expected):
    assert parse_printed_number(text) == (dec(expected) if expected else None)


@pytest.mark.parametrize("value", [True, None, "abc", "NaN", "Infinity", [], "1,5"])
def test_to_decimal_refuses(value):
    with pytest.raises(ValueError):
        to_decimal(value)


def test_to_decimal_keeps_what_was_written():
    assert to_decimal(0.1) == dec("0.1")
    assert to_decimal("1200.50") == dec("1200.50")
