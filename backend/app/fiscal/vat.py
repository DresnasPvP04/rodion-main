"""VAT calculator: pure functions on Decimal, with no I/O and no knowledge of the LLM."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.fiscal.money import HUNDRED, format_decimal, round_money
from app.fiscal.rules_loader import RuleError, VatRatesRule

Basis = Literal["HT", "TTC"]
MAX_AMOUNT = Decimal("1e12")


@dataclass(frozen=True)
class VatResult:
    amount_ht: Decimal
    vat_amount: Decimal
    amount_ttc: Decimal
    rate_percent: Decimal


def compute_vat(
    amount: Decimal, basis: Basis, rate_percent: Decimal, rule: VatRatesRule
) -> VatResult:
    """Rounding applies to the VAT amount; the third figure follows by addition or subtraction, so
    that HT + TVA = TTC always holds exactly."""
    check_amount(amount)
    check_rate(rate_percent, rule)
    if basis == "HT":
        vat = round_money(amount * rate_percent / HUNDRED)
        ht, ttc = amount, amount + vat
    else:
        vat = round_money(amount * rate_percent / (HUNDRED + rate_percent))
        ht, ttc = amount - vat, amount
    return VatResult(round_money(ht), vat, round_money(ttc), rate_percent)


def check_amount(amount: Decimal) -> None:
    if amount < 0 or amount > MAX_AMOUNT:
        raise RuleError("invalid_amount", "Le montant doit être positif et réaliste.")
    if amount != round_money(amount):
        raise RuleError("invalid_amount", "Le montant doit comporter au plus deux décimales.")


def check_rate(rate_percent: Decimal, rule: VatRatesRule) -> None:
    if rate_percent not in rule.rates_percent:
        allowed = ", ".join(f"{format_decimal(r)} %" for r in rule.rates_percent)
        raise RuleError(
            "invalid_rate",
            f"{format_decimal(rate_percent)} % n'est pas un taux de TVA prévu par la règle "
            f"{rule.id} (taux admis : {allowed}).",
        )


@dataclass(frozen=True)
class VatLine:
    label: str
    amount_ht: Decimal
    rate_percent: Decimal


@dataclass(frozen=True)
class VatStatement:
    lines: tuple[tuple[VatLine, VatResult], ...]
    total_ht: Decimal
    total_vat: Decimal
    total_ttc: Decimal
    by_rate: tuple[tuple[Decimal, Decimal, Decimal], ...]
    """(rate, HT base, VAT) for each rate used, highest rate first."""


def compute_statement(lines: Sequence[VatLine], rule: VatRatesRule) -> VatStatement:
    """VAT is rounded per line, then summed."""
    computed = tuple((ln, compute_vat(ln.amount_ht, "HT", ln.rate_percent, rule)) for ln in lines)
    zero = Decimal("0.00")
    rates = sorted({ln.rate_percent for ln in lines}, reverse=True)
    by_rate = tuple(
        (
            rate,
            sum((r.amount_ht for _, r in computed if r.rate_percent == rate), zero),
            sum((r.vat_amount for _, r in computed if r.rate_percent == rate), zero),
        )
        for rate in rates
    )
    total_ht = sum((r.amount_ht for _, r in computed), zero)
    total_vat = sum((r.vat_amount for _, r in computed), zero)
    return VatStatement(computed, total_ht, total_vat, total_ht + total_vat, by_rate)
