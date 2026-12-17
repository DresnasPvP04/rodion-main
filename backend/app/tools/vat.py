from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import Field

from app.agent.context import ToolContext
from app.agent.registry import DecimalArg, Tool, ToolArgs, ToolError, ToolResult
from app.fiscal.money import ROUNDING_LABEL, format_decimal
from app.fiscal.rules_loader import RuleError, VatRatesRule
from app.fiscal.vat import compute_vat

UNVERIFIED = "Le taux provient d'une règle qui n'a pas encore été vérifiée par une personne."


class CalculateVatArgs(ToolArgs):
    amount: DecimalArg = Field(description="Amount in dirhams, at most two decimals.")
    basis: Literal["HT", "TTC"] = Field(
        description="HT if the amount excludes VAT, TTC if it includes VAT. Ask if unclear."
    )
    rate_percent: DecimalArg = Field(
        description="VAT rate in percent, given by the user or found in the law. Never assumed."
    )
    operation_date: date | None = Field(
        None, description="Date of the operation, YYYY-MM-DD. Omit for today."
    )


def today() -> date:
    return datetime.now(UTC).date()


def describe_rule(rule: VatRatesRule) -> dict[str, Any]:
    return {
        "id": rule.id,
        "source": rule.source.label(),
        "verified": rule.verified,
        "effective_from": rule.effective_from.isoformat(),
        "effective_to": rule.effective_to.isoformat() if rule.effective_to else None,
    }


async def calculate_vat(args: CalculateVatArgs, ctx: ToolContext) -> ToolResult:
    day = args.operation_date or today()
    try:
        rule = ctx.rules.vat_rates_on(day)
        result = compute_vat(args.amount, args.basis, args.rate_percent, rule)
    except RuleError as exc:
        raise ToolError(exc.code, exc.message) from exc
    output: ToolResult = {
        "amount_ht": format(result.amount_ht, "f"),
        "vat_amount": format(result.vat_amount, "f"),
        "amount_ttc": format(result.amount_ttc, "f"),
        "rate_percent": format_decimal(result.rate_percent),
        "currency": "MAD",
        "rule": describe_rule(rule),
        "rounding": ROUNDING_LABEL,
        "assumptions": [
            f"Date de l'opération : {day.isoformat()}"
            + ("" if args.operation_date else " (date du jour, aucune date n'ayant été donnée)"),
            f"Le montant saisi est {args.basis}.",
            "Le calcul ne vérifie pas que ce taux s'applique à l'opération.",
        ],
    }
    if not rule.verified:
        output["verified"] = False
        output["warning"] = UNVERIFIED
    return output


CALCULATE_VAT = Tool(
    name="calculate_vat",
    label="Calcul de la TVA…",
    description=(
        "Compute VAT exactly: from an amount excluding tax (HT) or including tax (TTC) and a rate, "
        "return HT, VAT and TTC. Use it for every VAT figure, however simple. It accepts only "
        "rates in force on the operation date. It does not tell which rate applies to a product: "
        "that comes from search_fiscal_law or from the user."
    ),
    args_model=CalculateVatArgs,
    run=calculate_vat,
)
