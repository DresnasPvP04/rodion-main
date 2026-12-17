"""Deterministic checks on extracted invoice fields (§9.1). Catches what the model misread."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from app.fiscal.money import (
    CENT,
    HUNDRED,
    format_decimal,
    parse_printed_number,
    round_money,
)
from app.fiscal.rules_loader import RuleError, VatRatesRule

Severity = Literal["error", "warning"]


@dataclass(frozen=True)
class Issue:
    field: str
    code: str
    message: str
    severity: Severity = "error"


REQUIRED_FIELDS = {
    "seller_name": "Nom du vendeur",
    "invoice_number": "Numéro de facture",
    "invoice_date": "Date de la facture",
    "total_ht": "Total hors taxe",
    "total_vat": "Total TVA",
    "total_ttc": "Total TTC",
}
# Which identifiers are mandatory, and their formats, is a question for the human (Part C).
# Until it is answered they are extracted and displayed, not validated.
TEXT_FIELDS = (
    "seller_name", "seller_ice", "seller_tax_id", "seller_other_ids",
    "buyer_name", "buyer_ice", "buyer_tax_id", "invoice_number", "currency",
)  # fmt: skip
LINE_NUMBERS = ("quantity", "unit_price", "amount_ht", "vat_rate")


def normalize_and_check(
    raw: dict[str, Any], rates_on: Callable[[date], VatRatesRule]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return (normalised data with numbers as strings, issues)."""
    issues: list[Issue] = []

    def number(field: str, value: str | None) -> Decimal | None:
        if value is None or not value.strip():
            return None
        parsed = parse_printed_number(value)
        if parsed is None:
            issues.append(Issue(field, "unreadable_number", f"Nombre illisible : « {value} »."))
        return parsed

    data: dict[str, Any] = {name: (raw.get(name) or "").strip() or None for name in TEXT_FIELDS}
    invoice_date = _parse_date(raw.get("invoice_date"))
    data["invoice_date"] = invoice_date.isoformat() if invoice_date else None
    if raw.get("invoice_date") and invoice_date is None:
        issues.append(
            Issue("invoice_date", "unreadable_date", f"Date illisible : « {raw['invoice_date']} ».")
        )

    totals = {name: number(name, raw.get(name)) for name in ("total_ht", "total_vat", "total_ttc")}
    lines: list[dict[str, Any]] = []
    for index, item in enumerate(raw.get("line_items") or []):
        numbers = {n: number(f"line_items[{index}].{n}", item.get(n)) for n in LINE_NUMBERS}
        lines.append({"description": (item.get("description") or "").strip() or None, **numbers})

    for field, label in REQUIRED_FIELDS.items():
        absent = totals[field] is None if field in totals else data[field] is None
        already_reported = any(i.field == field for i in issues)
        if absent and not already_reported:
            issues.append(Issue(field, "missing_field", f"{label} : absent du document."))
    if not lines:
        issues.append(Issue("line_items", "missing_field", "Aucune ligne de facture lisible."))

    _check_lines(lines, totals["total_ht"], issues)
    _check_totals(totals, issues)
    _check_rates(lines, totals["total_vat"], invoice_date, rates_on, issues)

    data["line_items"] = [
        {k: _text(v) if k in LINE_NUMBERS else v for k, v in ln.items()} for ln in lines
    ]
    data.update({name: _text(value) for name, value in totals.items()})
    return data, [asdict(i) for i in issues]


def _check_lines(lines: list[dict[str, Any]], total: Decimal | None, issues: list[Issue]) -> None:
    amounts = [ln["amount_ht"] for ln in lines]
    for i, ln in enumerate(lines):
        if ln["amount_ht"] is None:
            field = f"line_items[{i}].amount_ht"
            if not any(issue.field == field for issue in issues):
                issues.append(Issue(field, "missing_field", f"Ligne {i + 1} : montant HT absent."))
        elif ln["quantity"] is not None and ln["unit_price"] is not None:
            expected = round_money(ln["quantity"] * ln["unit_price"])
            if abs(expected - ln["amount_ht"]) > CENT:
                # A warning: a discount printed elsewhere explains many of these.
                issues.append(
                    Issue(
                        f"line_items[{i}].amount_ht",
                        "line_amount_mismatch",
                        f"Ligne {i + 1} : quantité × prix unitaire = {expected}, "
                        f"montant indiqué {ln['amount_ht']}.",
                        "warning",
                    )
                )
    if amounts and total is not None and None not in amounts:
        lines_sum = sum(amounts, Decimal(0))
        if abs(lines_sum - total) > CENT:
            issues.append(
                Issue(
                    "total_ht",
                    "lines_total_mismatch",
                    f"La somme des lignes ({lines_sum}) diffère du total HT indiqué ({total}).",
                )
            )


def _check_totals(totals: dict[str, Decimal | None], issues: list[Issue]) -> None:
    ht, vat, ttc = totals["total_ht"], totals["total_vat"], totals["total_ttc"]
    if ht is not None and vat is not None and ttc is not None and abs(ht + vat - ttc) > CENT:
        issues.append(
            Issue(
                "total_ttc",
                "totals_mismatch",
                f"Total HT + TVA = {ht + vat}, total TTC indiqué {ttc}.",
            )
        )


def _check_rates(
    lines: list[dict[str, Any]],
    total_vat: Decimal | None,
    invoice_date: date | None,
    rates_on: Callable[[date], VatRatesRule],
    issues: list[Issue],
) -> None:
    rates = [ln["vat_rate"] for ln in lines]
    if not any(r is not None for r in rates):
        if lines:
            issues.append(
                Issue("line_items", "missing_vat_rate", "Aucun taux de TVA indiqué.", "warning")
            )
        return
    if invoice_date is None:
        issues.append(
            Issue(
                "invoice_date",
                "rate_check_skipped",
                "Taux de TVA non contrôlés : la date de la facture est inconnue.",
                "warning",
            )
        )
    else:
        try:
            rule = rates_on(invoice_date)
        except RuleError as exc:
            issues.append(
                Issue(
                    "invoice_date",
                    "rate_check_skipped",
                    f"Taux de TVA non contrôlés : {exc.message}",
                    "warning",
                )
            )
        else:
            for i, rate in enumerate(rates):
                # 0 marks an exempt line; whether the exemption applies is a legal question.
                if rate is not None and rate != 0 and rate not in rule.rates_percent:
                    issues.append(
                        Issue(
                            f"line_items[{i}].vat_rate",
                            "rate_not_in_rules",
                            f"Ligne {i + 1} : {format_decimal(rate)} % n'est pas un taux prévu "
                            f"à la date de la facture (règle {rule.id}).",
                        )
                    )
    complete = all(ln["vat_rate"] is not None and ln["amount_ht"] is not None for ln in lines)
    if complete and total_vat is not None:
        expected = sum(
            (round_money(ln["amount_ht"] * ln["vat_rate"] / HUNDRED) for ln in lines), Decimal(0)
        )
        # Rounding per line or on the total can differ by up to half a centime per line.
        if abs(expected - total_vat) > CENT * max(1, len(lines)):
            issues.append(
                Issue(
                    "total_vat",
                    "vat_total_mismatch",
                    f"TVA recalculée à partir des lignes : {expected}, TVA indiquée {total_vat}.",
                )
            )


def _parse_date(value: str | None) -> date | None:
    for pattern in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime((value or "").strip(), pattern).date()
        except ValueError:
            continue
    return None


def _text(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")
