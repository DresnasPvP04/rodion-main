from datetime import date

import pytest

from app.fiscal.invoice_checks import normalize_and_check
from app.fiscal.rules_loader import FiscalRules
from tests.conftest import fake_rule

RULES = FiscalRules((fake_rule(),), allow_unverified=True)


def invoice(**changes):
    line = {"description": "x", "quantity": "2", "unit_price": "50.00", "amount_ht": "100.00",
            "vat_rate": "50"}  # fmt: skip
    return {
        "seller_name": "Fictif SARL",
        "invoice_number": "F-1",
        "invoice_date": "2001-02-03",
        "line_items": [line],
        "total_ht": "100.00",
        "total_vat": "50.00",
        "total_ttc": "150.00",
    } | changes


def check(raw):
    data, issues = normalize_and_check(raw, RULES.vat_rates_on)
    return data, {(i["field"], i["code"]) for i in issues}


def test_consistent_invoice_has_no_issue():
    data, issues = check(invoice())
    assert issues == set()
    assert data["total_ttc"] == "150.00"
    assert data["invoice_date"] == "2001-02-03"


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"total_ttc": "151.00"}, ("total_ttc", "totals_mismatch")),
        ({"total_ht": "90.00", "total_ttc": "140.00"}, ("total_ht", "lines_total_mismatch")),
        ({"total_vat": "40.00", "total_ttc": "140.00"}, ("total_vat", "vat_total_mismatch")),
        ({"seller_name": None}, ("seller_name", "missing_field")),
        ({"invoice_number": " "}, ("invoice_number", "missing_field")),
        ({"total_vat": None}, ("total_vat", "missing_field")),
        ({"invoice_date": "31/02/2001"}, ("invoice_date", "unreadable_date")),
        ({"invoice_date": None}, ("invoice_date", "rate_check_skipped")),
        ({"invoice_date": "1990-01-01"}, ("invoice_date", "rate_check_skipped")),
        ({"total_ht": "1.234"}, ("total_ht", "unreadable_number")),
        ({"line_items": []}, ("line_items", "missing_field")),
    ],
)
def test_issue_is_reported(changes, expected):
    assert expected in check(invoice(**changes))[1]


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"vat_rate": "33"}, ("line_items[0].vat_rate", "rate_not_in_rules")),
        ({"amount_ht": None}, ("line_items[0].amount_ht", "missing_field")),
        ({"quantity": "3"}, ("line_items[0].amount_ht", "line_amount_mismatch")),
        ({"vat_rate": None}, ("line_items", "missing_vat_rate")),
    ],
)
def test_line_issue_is_reported(changes, expected):
    raw = invoice()
    raw["line_items"] = [raw["line_items"][0] | changes]
    assert expected in check(raw)[1]


def test_one_centime_is_tolerated():
    assert check(invoice(total_ttc="150.01"))[1] == set()
    assert check(invoice(total_ttc="150.02"))[1] == {("total_ttc", "totals_mismatch")}


def test_french_dates_and_numbers_are_normalised():
    data, issues = check(invoice(invoice_date="03/02/2001", total_ttc="150,00 DH"))
    assert data["invoice_date"] == date(2001, 2, 3).isoformat()
    assert issues == set()


@pytest.mark.parametrize(
    "changes",
    [
        {"total_ht": "9" * 40},
        {"total_ttc": "1" + "0" * 5000},
        {"total_vat": "0." + "1" * 30},
        {"line_items": [{"quantity": "9" * 20, "unit_price": "9" * 20, "amount_ht": "1"}]},
        {"line_items": [{"amount_ht": "9" * 30, "vat_rate": "50"}]},
    ],
)
def test_absurd_numbers_are_unreadable_not_a_crash(changes):
    _, issues = check(invoice(**changes))
    assert "unreadable_number" in {code for _, code in issues}


def test_the_largest_accepted_numbers_can_be_multiplied():
    most = "999999999999.999999"
    line = {"quantity": most, "unit_price": most, "amount_ht": most, "vat_rate": most}
    _, issues = check(invoice(line_items=[line], total_ht=most, total_vat=most, total_ttc=most))
    assert "unreadable_number" not in {code for _, code in issues}
