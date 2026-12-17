"""Opt-in checks against the real Gemini API (§16.2).

    make live        (from the root; reads the key from .env)

They use GEMINI_API_KEY, GEMINI_MODEL and EMBEDDING_MODEL, and cost a few cents at most.
"""

import math
import os

import pytest
from google.genai import types

from app.fixtures import invoice_pdf, sample_invoice, scanned
from app.llm.gemini import GeminiClient
from app.rag.embedder import GeminiEmbedder
from app.tools.invoices import INSTRUCTION, InvoiceFields

pytestmark = [
    pytest.mark.live,
    pytest.mark.timeout(180),
    pytest.mark.skipif(not os.environ.get("RUN_LIVE_TESTS"), reason="RUN_LIVE_TESTS is not set"),
]


@pytest.fixture
def gemini():
    return GeminiClient(os.environ["GEMINI_API_KEY"], os.environ["GEMINI_MODEL"])


async def test_text_generation(gemini):
    question = types.Content(role="user", parts=[types.Part(text="Réponds par le seul mot : oui")])
    chunks = [c async for c in gemini.stream(system="Sois bref.", contents=[question], tools=[])]
    assert "oui" in "".join(c.text or "" for c in chunks).lower()
    assert chunks[-1].response.usage.output_tokens > 0


async def test_function_calling_through_the_real_loop(alice, services, gemini):
    services.llm = gemini
    text = "Calcule la TVA sur 1000 DH HT au taux de 12,5 %."  # a fictitious rate of the fixtures
    sse = await alice.send(await alice.conversation(), text)
    assert "tool_start" in sse.names(), sse.raw
    assert sse.last("tool_start")["tool"] == "calculate_vat"
    content = sse.last("message_end")["content"].replace(" ", "").replace(" ", "")
    assert "125" in content
    assert "1125" in content.replace("\xa0", "").replace(".", "").replace(",", "")


@pytest.mark.parametrize("photo", [False, True], ids=["pdf", "scan"])
async def test_invoice_extraction(gemini, photo):
    invoice = sample_invoice()
    data, mime = invoice_pdf(invoice), "application/pdf"
    if photo:
        data, mime = scanned(data), "image/jpeg"
    fields = await gemini.read_document(
        instruction=INSTRUCTION, data=data, mime_type=mime, schema=InvoiceFields
    )
    assert fields.invoice_number == invoice.number
    assert fields.seller_name == invoice.seller
    assert len(fields.line_items) == len(invoice.lines)
    assert fields.buyer_ice is None  # not printed on the document


async def test_embeddings_rank_related_text_first():
    embedder = GeminiEmbedder(os.environ["GEMINI_API_KEY"], os.environ["EMBEDDING_MODEL"], 1536)
    query = await embedder.embed_query("Comment nourrir un chat ?")
    near, far = await embedder.embed_documents(
        ["Animaux", "Routes"], ["Les chats mangent des croquettes.", "Le pont est en béton."]
    )
    assert len(query) == 1536
    assert math.sumprod(query, near) > math.sumprod(query, far)
