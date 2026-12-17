"""An LLM without a network.

`FakeLLM(script=[...])` replays prepared turns and drives the agent-loop tests.
`FakeLLM()` applies a few keyword rules, so that the whole application can be used and
demonstrated with LLM_PROVIDER=fake. Its answers only restate tool results and say that they come
from the simulated model. It contains no fiscal knowledge.
"""

import asyncio
import re
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from google.genai import types
from pydantic import BaseModel

from app.llm.base import LLMChunk, LLMError, LLMResponse, Usage

NOTICE = "*(Réponse du modèle simulé `FakeLLM` : aucun modèle de langage n'est connecté.)*\n\n"


@dataclass
class FakeTurn:
    text: str = ""
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    error: str | None = None
    delay: float = 0
    """Seconds to wait between two pieces of text."""


Script = Sequence[FakeTurn | Callable[[Sequence[types.Content]], FakeTurn]]


class FakeLLM:
    model = "fake"

    def __init__(
        self,
        script: Script | None = None,
        document: Callable[[bytes, str, type[BaseModel]], BaseModel] | None = None,
    ) -> None:
        self.script = list(script) if script is not None else None
        self.document = document
        self.requests: list[list[types.Content]] = []
        self.systems: list[str] = []

    async def stream(
        self,
        *,
        system: str,
        contents: Sequence[types.Content],
        tools: Sequence[types.FunctionDeclaration],
    ) -> AsyncIterator[LLMChunk]:
        self.requests.append(list(contents))
        self.systems.append(system)
        if self.script is None:
            turn = _demo_turn(contents)
        else:
            step = self.script.pop(0)
            turn = step(contents) if callable(step) else step
        if turn.error:
            raise LLMError(turn.error)
        parts: list[types.Part] = []
        for piece in re.findall(r"\S+\s*|\s+", turn.text):
            await asyncio.sleep(turn.delay)
            yield LLMChunk(text=piece)
        if turn.text:
            parts.append(types.Part(text=turn.text))
        calls = [
            types.FunctionCall(id=f"call-{len(self.requests)}-{i}", name=name, args=args)
            for i, (name, args) in enumerate(turn.calls)
        ]
        # A signature on the first call, as Gemini sends it; tests check that it is returned.
        parts += [
            types.Part(function_call=c, thought_signature=b"fake-signature" if i == 0 else None)
            for i, c in enumerate(calls)
        ]
        size = sum(len(p.text or "") for c in contents for p in c.parts or [])
        yield LLMChunk(
            response=LLMResponse(
                content=types.Content(role="model", parts=parts),
                function_calls=calls,
                usage=Usage(size // 4, len(turn.text) // 4),
            )
        )

    async def read_document[T: BaseModel](
        self, *, instruction: str, data: bytes, mime_type: str, schema: type[T]
    ) -> T:
        if self.document:
            result = self.document(data, mime_type, schema)
            assert isinstance(result, schema)
            return result
        return schema.model_validate(_read_synthetic_invoice(data, mime_type))


# --- demonstration behaviour -------------------------------------------------------------------

_NUMBER = r"\d[\d\s  ]*(?:[.,]\d+)?"


def _demo_turn(contents: Sequence[types.Content]) -> FakeTurn:
    """First call of a turn: pick a tool. Second call: restate what the tools returned."""
    results = [
        p.function_response
        for p in (contents[-1].parts or [])
        if p.function_response and p.function_response.response is not None
    ]
    if results:
        text = "\n\n".join(_restate(r.name or "", r.response or {}) for r in results)
        return FakeTurn(text=NOTICE + text, delay=0.01)

    parts = [p.text or "" for p in contents[-1].parts or []]
    question = parts[0] if parts else ""
    note = "\n".join(p.text or "" for c in contents for p in c.parts or [])
    lowered = question.lower()

    if files := re.findall(r'"file_id": "([0-9a-f-]{36})"', "\n".join(parts[1:])):
        return FakeTurn(calls=[("extract_invoice_data", {"file_id": f}) for f in files])
    if re.search(r"\brapport|\breport\b|\bpdf\b", lowered):
        if ids := re.findall(r"extraction_id=([0-9a-f-]{36})", note):
            args = {"title": "Contrôle de facture", "extraction_id": ids[-1]}
            return FakeTurn(calls=[("generate_vat_report", args)])
        if vat := _vat_arguments(lowered):
            line = {
                "label": "Opération",
                "amount_ht": vat["amount"],
                "rate_percent": vat["rate_percent"],
            }
            args = {"title": "Calcul de TVA", "lines": [line]}
            return FakeTurn(calls=[("generate_vat_report", args)])
        return FakeTurn(text=NOTICE + "Indiquez un montant HT et un taux, ou joignez une facture.")
    if vat := _vat_arguments(lowered):
        return FakeTurn(calls=[("calculate_vat", vat)])
    year = re.search(r"\b(20\d\d)\b", lowered)
    edition = {"edition_year": int(year.group(1))} if year else {}
    if article := re.search(
        r"\barticle\s+(premier|\d+(?:\s*(?:bis|ter|quater|quinquies))?)", lowered
    ):
        return FakeTurn(calls=[("get_article", {"article_number": article.group(1), **edition})])
    if re.fullmatch(r"\W*(bonjour|salut|hello|hi|merci|السلام عليكم|مرحبا)\W*", lowered):
        return FakeTurn(text=NOTICE + "Bonjour. Posez une question sur les textes chargés.")
    return FakeTurn(calls=[("search_fiscal_law", {"query": question[:400] or "?", **edition})])


def _vat_arguments(question: str) -> dict[str, Any] | None:
    rate = re.search(r"(\d+(?:[.,]\d+)?)\s*%", question)
    rest = question[: rate.start()] + question[rate.end() :] if rate else question
    amounts = re.findall(_NUMBER, rest)
    if not rate or not amounts or not re.search(r"tva|vat|ttc|\bht\b|ضريبة", question):
        return None
    amount = max(amounts, key=len)
    return {
        "amount": re.sub(r"\s", "", amount).replace(",", "."),
        "basis": "TTC" if re.search(r"\bttc\b", question) and "ht" not in question else "HT",
        "rate_percent": rate.group(1).replace(",", "."),
    }


def _restate(tool: str, result: dict[str, Any]) -> str:
    if error := result.get("error"):
        return f"L'outil `{tool}` a répondu : {error['message']}"
    if tool == "calculate_vat":
        text = (
            f"- Montant HT : **{result['amount_ht']}**\n- TVA ({result['rate_percent']} %) : "
            f"**{result['vat_amount']}**\n- Montant TTC : **{result['amount_ttc']}**"
        )
        return text + (f"\n\n⚠️ {result['warning']}" if result.get("warning") else "")
    if tool in ("search_fiscal_law", "get_article"):
        chunks = result.get("results", [])[:3]
        if not chunks:
            return "Aucun passage correspondant dans les textes chargés."
        lines = [
            f"- {c['document']} (édition {c['edition_year']}), {c['location']} : "
            f"« {' '.join(c['text'].split())[:220]}… » [{c['ref']}]"
            for c in chunks
        ]
        return "Passages trouvés :\n\n" + "\n".join(lines)
    if tool == "extract_invoice_data":
        count = len(result["issues"])
        return (
            f"Facture lue : {count} point(s) à vérifier. Le détail est affiché ci-dessous. "
            "Confirmez-vous ces données, ou souhaitez-vous les corriger ?"
        )
    if tool == "generate_vat_report":
        totals = result["totals"]
        return f"Rapport prêt : {result['filename']} (total TTC **{totals['amount_ttc']}**)."
    return "Outil exécuté."


def _read_synthetic_invoice(data: bytes, mime_type: str) -> dict[str, Any]:
    """Reads the text layer of invoices made by `app.cli.make_fixtures` ("Libellé : valeur").
    Anything else yields empty fields, which the validators then report as missing."""
    if mime_type != "application/pdf":
        return {}
    import pymupdf

    with pymupdf.open(stream=data, filetype="pdf") as doc:
        lines = [line.strip() for page in doc for line in str(page.get_text()).splitlines()]
    labels = {
        "Vendeur": "seller_name",
        "ICE vendeur": "seller_ice",
        "IF vendeur": "seller_tax_id",
        "Client": "buyer_name",
        "ICE client": "buyer_ice",
        "Facture N°": "invoice_number",
        "Date": "invoice_date",
        "Devise": "currency",
        "Total HT": "total_ht",
        "Total TVA": "total_vat",
        "Total TTC": "total_ttc",
    }
    result: dict[str, Any] = {"line_items": []}
    for line in lines:
        label, separator, value = line.partition(" : ")
        if separator and label in labels:
            result[labels[label]] = value.strip() or None
        elif line.startswith("Ligne | "):
            _, description, quantity, unit_price, amount, rate = line.split(" | ")
            result["line_items"].append(
                {
                    "description": description,
                    "quantity": quantity,
                    "unit_price": unit_price,
                    "amount_ht": amount,
                    "vat_rate": rate.removesuffix("%").strip(),
                }
            )
    return result
