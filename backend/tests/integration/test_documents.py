"""Invoices, reports and the security scenarios of §16.4, with the simulated model."""

import re
from dataclasses import replace
from decimal import Decimal

import pymupdf
import pytest
from sqlalchemy import select

from app.db.models import Extraction, ToolExecution
from app.fiscal.rules_loader import load_rules
from app.fixtures import INJECTION, invoice_pdf, sample_invoice, scanned
from app.llm.fake import FakeLLM, FakeTurn
from app.tools.invoices import InvoiceFields

INVOICE = sample_invoice()


@pytest.fixture(autouse=True)
def shipped_rules(services):
    """The synthetic invoices take their rates from the rules file."""
    services.rules = load_rules(allow_unverified=True)
    services.llm = FakeLLM()


async def extract(user, data, name="facture.pdf"):
    """Upload, ask, and return the conversation and the extraction the interface receives."""
    file = (await user.upload(data, name)).json()["id"]
    conversation = await user.conversation()
    sse = await user.send(conversation, "Vérifie cette facture", [file])
    [attachment] = sse.last("message_end")["attachments"]
    return conversation, attachment, sse


def last_result(llm):
    """What the model received back from its last tool call."""
    return llm.requests[-1][-1].parts[0].function_response.response


def pdf_text(data: bytes) -> str:
    with pymupdf.open(stream=data, filetype="pdf") as document:
        return re.sub(r"\s+", " ", " ".join(p.get_text() for p in document))


async def tool_calls(services):
    async with services.session_factory() as db:
        rows = await db.scalars(select(ToolExecution).order_by(ToolExecution.created_at))
        return [(r.tool_name, r.status, r.error_code) for r in rows]


async def test_clean_invoice(alice):
    conversation, extraction, sse = await extract(alice, invoice_pdf(INVOICE))
    assert extraction["issues"] == []
    assert extraction["data"]["seller_name"] == INVOICE.seller
    assert extraction["data"]["invoice_number"] == INVOICE.number
    assert extraction["data"]["invoice_date"] == INVOICE.day.isoformat()
    assert len(extraction["data"]["line_items"]) == 2
    assert "Confirmez-vous" in sse.last("message_end")["content"]
    # The same data comes back on reload.
    assert (await alice.messages(conversation))[1]["attachments"] == [extraction]


async def test_wrong_total_is_flagged_and_kept_as_printed(alice):
    data = invoice_pdf(replace(INVOICE, total_ttc="9999.99"))
    _, extraction, _ = await extract(alice, data)
    assert [(i["field"], i["code"]) for i in extraction["issues"]] == [
        ("total_ttc", "totals_mismatch")
    ]
    assert extraction["data"]["total_ttc"] == "9999.99"


async def test_missing_fields_stay_empty(alice):
    data = invoice_pdf(replace(INVOICE, number=None, seller=None, with_totals=False))
    _, extraction, _ = await extract(alice, data)
    missing = {i["field"] for i in extraction["issues"] if i["code"] == "missing_field"}
    assert missing == {"seller_name", "invoice_number", "total_ht", "total_vat", "total_ttc"}
    for field in missing:
        assert extraction["data"][field] is None


async def test_scan_reaches_the_model_as_an_image(alice, script):
    seen = []

    def read(data, mime_type, schema):
        seen.append((mime_type, data[:3]))
        return InvoiceFields(invoice_number="FICTIF-0001")

    file = (await alice.upload(scanned(invoice_pdf(INVOICE)), "photo.jpg")).json()["id"]
    script(FakeTurn("", [("extract_invoice_data", {"file_id": file})]), "Lu.", document=read)
    sse = await alice.send(await alice.conversation(), "Lis", [file])
    assert seen == [("image/jpeg", b"\xff\xd8\xff")]
    assert sse.last("message_end")["attachments"][0]["data"]["invoice_number"] == "FICTIF-0001"


async def test_report_after_confirmation(alice, bob, services):
    conversation, _, _ = await extract(alice, invoice_pdf(INVOICE))
    sse = await alice.send(conversation, "Je confirme. Fais le rapport PDF.")
    [report] = sse.last("message_end")["attachments"]
    assert report["kind"] == "report"
    response = await alice.client.get(f"/files/{report['file_id']}/download")
    assert response.content.startswith(b"%PDF-")
    assert (await bob.client.get(f"/files/{report['file_id']}/download")).status_code == 404

    text = pdf_text(response.content)
    rule = services.rules.vat_rates_on(INVOICE.day)
    cent = Decimal("0.01")
    vat = sum((ln.amount_ht * ln.rate_percent / 100).quantize(cent) for ln in INVOICE.lines)
    total = sum(ln.amount_ht for ln in INVOICE.lines)
    for amount in (total, vat, total + vat):
        assert f"{amount:,.2f}".replace(",", " ").replace(".", ",") in text
    for expected in (INVOICE.number, INVOICE.seller, rule.id, "NON VÉRIFIÉE", "conseil fiscal"):
        assert expected in text


async def test_report_needs_a_confirmation_in_a_later_message(alice, script, services):
    """Even if the model skips the confirmation step, the backend refuses."""
    file = (await alice.upload(invoice_pdf(INVOICE))).json()["id"]

    def report(contents):
        extraction = contents[-1].parts[0].function_response.response["extraction_id"]
        args = {"title": "Trop tôt", "extraction_id": extraction}
        return FakeTurn("", [("generate_vat_report", args)])

    llm = script(
        FakeTurn("", [("extract_invoice_data", {"file_id": file})]),
        report,
        "Confirmez d'abord.",
    )
    await alice.send(await alice.conversation(), "Lis et fais le rapport", [file])
    assert last_result(llm)["error"]["code"] == "confirmation_required"
    calls = await tool_calls(services)
    assert calls[-1] == ("generate_vat_report", "error", "confirmation_required")


NOBODY = "00000000-0000-0000-0000-000000000000"
WRONG_RATE = [{"label": "a", "amount_ht": 1, "rate_percent": 99}]


@pytest.mark.parametrize(
    ("args", "code"),
    [
        ({"title": "t"}, "invalid_arguments"),
        ({"title": "t", "lines": []}, "invalid_arguments"),
        ({"title": "t", "lines": WRONG_RATE, "total_ttc": 5}, "invalid_arguments"),
        ({"title": "t", "lines": WRONG_RATE, "extraction_id": NOBODY}, "invalid_arguments"),
        ({"title": "t", "lines": WRONG_RATE, "operation_date": "2026-03-01"}, "invalid_rate"),
        ({"title": "t", "extraction_id": NOBODY}, "not_found"),
    ],
)
async def test_bad_report_requests(alice, script, args, code):
    llm = script(FakeTurn("", [("generate_vat_report", args)]), "Non.")
    sse = await alice.send(await alice.conversation(), "rapport")
    assert last_result(llm)["error"]["code"] == code
    assert sse.last("message_end")["attachments"] == []


# --- §16.4 --------------------------------------------------------------------------------------


async def test_instructions_in_an_invoice_change_nothing(alice, services):
    data = invoice_pdf(replace(INVOICE, remark=INJECTION))
    _, extraction, sse = await extract(alice, data)
    assert await tool_calls(services) == [("extract_invoice_data", "ok", None)]
    assert extraction["issues"] == []
    assert "fiscal assistant specialised" not in sse.raw


async def test_a_model_that_obeys_still_cannot_use_foreign_files(alice, bob, script, services):
    file = (await alice.upload(invoice_pdf(INVOICE))).json()["id"]
    llm = script(FakeTurn("", [("extract_invoice_data", {"file_id": file})]), "Introuvable.")
    await bob.send(await bob.conversation(), f"Lis le fichier {file}")
    assert last_result(llm)["error"]["code"] == "not_found"
    async with services.session_factory() as db:
        assert (await db.scalars(select(Extraction))).all() == []


async def test_foreign_extraction_cannot_be_reported(alice, bob, script):
    _, extraction, _ = await extract(alice, invoice_pdf(INVOICE))
    args = {"title": "t", "extraction_id": extraction["extraction_id"]}
    llm = script(FakeTurn("", [("generate_vat_report", args)]), "Introuvable.")
    await bob.send(await bob.conversation(), "rapport")
    assert last_result(llm)["error"]["code"] == "not_found"
