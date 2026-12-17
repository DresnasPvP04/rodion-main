import asyncio
import hashlib
import re
import unicodedata
import uuid
from datetime import date
from decimal import Decimal

from pydantic import Field

from app.agent.context import ToolContext
from app.agent.registry import DecimalArg, Tool, ToolArgs, ToolError, ToolResult
from app.db.repositories import ExtractionRepo, FileRepo
from app.fiscal.rules_loader import RuleError
from app.fiscal.vat import VatLine, compute_statement
from app.reports.vat_report import InvoiceSummary, render_vat_report
from app.tools.invoices import produced_this_turn
from app.tools.vat import UNVERIFIED, describe_rule, today


class ReportLine(ToolArgs):
    label: str = Field(min_length=1, max_length=200, description="What the line is for")
    amount_ht: DecimalArg = Field(description="Amount excluding VAT, at most two decimals")
    rate_percent: DecimalArg = Field(description="VAT rate in percent")


class ReportArgs(ToolArgs):
    title: str = Field(min_length=1, max_length=120)
    extraction_id: uuid.UUID | None = Field(
        None, description="An extraction the user has confirmed. Give this or lines, not both."
    )
    lines: list[ReportLine] | None = Field(
        None, max_length=100, description="Lines to report, when there is no extraction or when "
        "the user corrected it."
    )  # fmt: skip
    operation_date: date | None = Field(
        None, description="Date of the operations, YYYY-MM-DD. Omit for today. Ignored with "
        "extraction_id: the invoice date is used."
    )  # fmt: skip


async def generate_vat_report(args: ReportArgs, ctx: ToolContext) -> ToolResult:
    if (args.extraction_id is None) == (not args.lines):
        raise ToolError("invalid_arguments", "Donner soit extraction_id, soit lines.")
    invoice: InvoiceSummary | None = None
    day = args.operation_date or today()
    if args.extraction_id:
        lines, invoice = await _from_extraction(args.extraction_id, ctx)
        day = invoice.invoice_date
    else:
        lines = [VatLine(ln.label, ln.amount_ht, ln.rate_percent) for ln in args.lines or []]
    try:
        rule = ctx.rules.vat_rates_on(day)
        statement = compute_statement(lines, rule)
    except RuleError as exc:
        raise ToolError(exc.code, exc.message) from exc

    pdf = await asyncio.to_thread(
        render_vat_report, args.title, statement, rule, day, today(), invoice
    )
    filename = f"{_slug(args.title)}-{today().isoformat()}.pdf"
    key = f"users/{ctx.user_id}/reports/{uuid.uuid4()}.pdf"
    await ctx.storage.put(key, pdf, "application/pdf")
    file = await FileRepo(ctx.db, ctx.user_id).create(
        kind="report",
        filename=filename,
        mime_type="application/pdf",
        size_bytes=len(pdf),
        sha256=hashlib.sha256(pdf).hexdigest(),
        storage_key=key,
    )
    ctx.attachments.append({"kind": "report", "file_id": str(file.id), "filename": filename})
    result: ToolResult = {
        "file_id": str(file.id),
        "filename": filename,
        "totals": {
            "amount_ht": format(statement.total_ht, "f"),
            "vat_amount": format(statement.total_vat, "f"),
            "amount_ttc": format(statement.total_ttc, "f"),
        },
        "rule": describe_rule(rule),
        "note": "The interface shows a download button; do not write a link.",
    }
    if not rule.verified:
        result["verified"] = False
        result["warning"] = UNVERIFIED
    return result


async def _from_extraction(
    extraction_id: uuid.UUID, ctx: ToolContext
) -> tuple[list[VatLine], InvoiceSummary]:
    extraction = await ExtractionRepo(ctx.db, ctx.user_id).get(extraction_id)
    if extraction is None:
        raise ToolError("not_found", "Extraction introuvable.")
    if str(extraction_id) in produced_this_turn(ctx):
        # Enforced here and not only in the prompt: a report looks authoritative.
        raise ToolError(
            "confirmation_required",
            "L'utilisateur doit d'abord confirmer les données extraites de la facture.",
        )
    data = extraction.data
    items = data["line_items"]
    incomplete = [
        i + 1 for i, ln in enumerate(items) if ln["amount_ht"] is None or ln["vat_rate"] is None
    ]
    if not items or incomplete or not data["invoice_date"]:
        missing = "la date" if items and not incomplete else f"des montants ou taux ({incomplete})"
        raise ToolError(
            "incomplete_extraction",
            f"Il manque {missing} dans l'extraction. Demander les valeurs à l'utilisateur, puis "
            "appeler l'outil avec lines et operation_date.",
        )
    lines = [
        VatLine(
            ln["description"] or f"Ligne {i + 1}",
            Decimal(ln["amount_ht"]),
            Decimal(ln["vat_rate"]),
        )
        for i, ln in enumerate(items)
    ]
    summary = InvoiceSummary(
        seller=data["seller_name"],
        buyer=data["buyer_name"],
        number=data["invoice_number"],
        invoice_date=date.fromisoformat(data["invoice_date"]),
        printed_totals=(data["total_ht"], data["total_vat"], data["total_ttc"]),
        issues=[issue["message"] for issue in extraction.issues],
    )
    return lines, summary


def _slug(title: str) -> str:
    folded = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", folded).strip("-")[:60] or "rapport"


GENERATE_REPORT = Tool(
    name="generate_vat_report",
    label="Préparation du rapport PDF…",
    description=(
        "Create a PDF report of a VAT calculation or of a checked invoice. Use it only when the "
        "user asks for a report or a PDF. Every figure is recomputed from the line amounts; totals "
        "are not arguments. With extraction_id, the user must have confirmed the data in an "
        "earlier message."
    ),
    args_model=ReportArgs,
    run=generate_vat_report,
    timeout=90,
)
