"""PDF of a VAT calculation or invoice check. It prints calculator output and nothing else."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import TableBordersLayout
from fpdf.fonts import FontFace

from app.fiscal.money import ROUNDING_LABEL, format_decimal
from app.fiscal.rules_loader import VatRatesRule
from app.fiscal.vat import VatStatement

FONTS = Path(__file__).parent / "fonts"
INK, MUTED, ACCENT, WARN = (28, 33, 40), (98, 106, 117), (20, 83, 75), (146, 64, 14)
DISCLAIMER = (
    "Document produit automatiquement à titre d'information. "
    "Il ne constitue pas un conseil fiscal professionnel."
)


@dataclass(frozen=True)
class InvoiceSummary:
    seller: str | None
    buyer: str | None
    number: str | None
    invoice_date: date
    printed_totals: tuple[str | None, str | None, str | None]
    issues: list[str] = field(default_factory=list)


def money(value: Decimal | str | None) -> str:
    """1234.5 → "1 234,50"."""
    if value is None:
        return "—"
    return f"{Decimal(value):,.2f}".replace(",", " ").replace(".", ",")


class _Report(FPDF):
    def __init__(self, generated_on: date) -> None:
        super().__init__(format="A4")
        self.generated_on = generated_on
        self.add_font("DejaVu", "", FONTS / "DejaVuSans.ttf")
        self.add_font("DejaVu", "B", FONTS / "DejaVuSans-Bold.ttf")
        self.set_text_shaping(True)  # Arabic names: letter joining and right-to-left order
        self.set_margins(18, 18, 18)
        self.set_auto_page_break(True, margin=24)
        self.add_page()

    def footer(self) -> None:
        self.set_y(-18)
        self.set_font("DejaVu", "", 7.5)
        self.set_text_color(*MUTED)
        self.multi_cell(0, 4, DISCLAIMER, align="C", new_x="LMARGIN", new_y="NEXT")
        self.cell(0, 4, f"Généré le {self.generated_on:%d/%m/%Y} · page {self.page_no()}/{{nb}}",
                  align="C")  # fmt: skip

    def heading(self, text: str) -> None:
        self.ln(5)
        self.set_font("DejaVu", "B", 11)
        self.set_text_color(*ACCENT)
        self.cell(0, 7, text, new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(*INK)
        self.set_font("DejaVu", "", 9)

    def line_of_text(self, text: str, color: tuple[int, int, int] = INK) -> None:
        self.set_font("DejaVu", "", 9)
        self.set_text_color(*color)
        self.multi_cell(0, 5, text, new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(*INK)

    def grid(self, rows: list[list[str]], widths: tuple[int, ...], bold_last: bool = False) -> None:
        self.set_font("DejaVu", "", 9)
        self.set_draw_color(200, 205, 211)
        with self.table(
            col_widths=widths,
            text_align=("LEFT", *["RIGHT"] * (len(widths) - 1)),
            borders_layout=TableBordersLayout.HORIZONTAL_LINES,
            headings_style=FontFace(emphasis="BOLD", color=MUTED),
            line_height=6,
            padding=1,
        ) as table:
            for i, cells in enumerate(rows):
                last = bold_last and i == len(rows) - 1
                row = table.row(style=FontFace(emphasis="BOLD") if last else None)
                for cell in cells:
                    row.cell(cell)


def render_vat_report(
    title: str,
    statement: VatStatement,
    rule: VatRatesRule,
    operation_date: date,
    generated_on: date,
    invoice: InvoiceSummary | None = None,
) -> bytes:
    pdf = _Report(generated_on)
    pdf.set_title(title)
    pdf.set_font("DejaVu", "B", 16)
    pdf.set_text_color(*INK)
    pdf.multi_cell(0, 8, title, new_x="LMARGIN", new_y="NEXT")
    pdf.line_of_text(f"Date de l'opération : {operation_date:%d/%m/%Y} · montants en dirhams (MAD)",
                     MUTED)  # fmt: skip

    if invoice:
        pdf.heading("Facture")
        for label, value in (
            ("Numéro", invoice.number),
            ("Vendeur", invoice.seller),
            ("Client", invoice.buyer),
        ):
            pdf.line_of_text(f"{label} : {value or '—'}")

    pdf.heading("Calcul")
    rows = [["Libellé", "HT", "Taux", "TVA", "TTC"]]
    rows += [
        [
            line.label,
            money(result.amount_ht),
            f"{format_decimal(result.rate_percent)} %",
            money(result.vat_amount),
            money(result.amount_ttc),
        ]
        for line, result in statement.lines
    ]
    rows.append(
        ["Total", money(statement.total_ht), "", money(statement.total_vat),
         money(statement.total_ttc)]
    )  # fmt: skip
    pdf.grid(rows, (62, 30, 18, 30, 34), bold_last=True)

    if len(statement.by_rate) > 1:
        pdf.heading("TVA par taux")
        rows = [["Taux", "Base HT", "TVA"]]
        rows += [[f"{format_decimal(r)} %", money(b), money(v)] for r, b, v in statement.by_rate]
        pdf.grid(rows, (40, 60, 60))

    if invoice:
        computed = (statement.total_ht, statement.total_vat, statement.total_ttc)
        pdf.heading("Comparaison avec la facture")
        rows = [["", "Recalculé", "Indiqué sur la facture", "Écart"]]
        for label, ours, printed in zip(
            ("Total HT", "Total TVA", "Total TTC"), computed, invoice.printed_totals, strict=True
        ):
            gap = "—" if printed is None else money(Decimal(printed) - ours)
            rows.append([label, money(ours), money(printed), gap])
        pdf.grid(rows, (40, 44, 50, 40))
        if invoice.issues:
            pdf.heading("Points relevés lors du contrôle")
            for issue in invoice.issues:
                pdf.line_of_text(f"• {issue}")

    pdf.heading("Règle et source")
    pdf.line_of_text(f"{rule.description} (règle {rule.id}).")
    pdf.line_of_text(f"Source : {rule.source.label()}.")
    if rule.verified:
        pdf.line_of_text(f"Règle vérifiée par {rule.verified_by} le {rule.verified_on:%d/%m/%Y}.")
    else:
        pdf.line_of_text("Règle NON VÉRIFIÉE par une personne : à contrôler avant usage.", WARN)
    pdf.line_of_text(f"Arrondi : {ROUNDING_LABEL}, appliqué à la TVA de chaque ligne.")
    pdf.line_of_text(
        "Ce document ne vérifie pas que les taux utilisés s'appliquent aux opérations décrites."
    )
    return bytes(pdf.output())
