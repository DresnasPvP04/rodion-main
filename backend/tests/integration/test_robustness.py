"""Unusual input and failing dependencies. Each case here used to be a 500, a hang or a leak."""

import asyncio
import io
import os
import uuid
from pathlib import Path

from PIL import Image
from pydantic import SecretStr
from qdrant_client.http.exceptions import ResponseHandlingException
from sqlalchemy import func, select

from app.agent.turn import TurnService
from app.db.models import Extraction, ToolExecution
from app.db.repositories import FileRepo
from app.fiscal.rules_loader import load_rules
from app.fixtures import invoice_pdf, sample_invoice
from app.llm.fake import FakeLLM, FakeTurn
from app.storage import StorageError
from app.storage.local import LocalStorage
from app.tools.invoices import InvoiceFields
from tests.conftest import PASSWORD

NUL = "\x00"
INVOICE = invoice_pdf(sample_invoice())


def error_code(response) -> str:
    return response.json()["error"]["code"]


def stored(settings) -> list[Path]:
    return [p for p in Path(settings.local_storage_path).rglob("*") if p.is_file()]


async def broken_storage(*_args, **_kwargs):
    raise StorageError("down")


async def unreachable(*_args, **_kwargs):
    raise ResponseHandlingException(OSError("unreachable"))


# --- characters that PostgreSQL refuses ---------------------------------------------------------


async def test_unstorable_characters_in_requests_are_removed(alice, script):
    conversation = await alice.conversation()
    renamed = await alice.client.patch(
        f"/conversations/{conversation}", json={"title": f"Tit{NUL}re"}
    )
    assert renamed.json()["title"] == "Titre"

    script(f"Rép{NUL}onse")
    sse = await alice.send(conversation, f"Ques{NUL}tion")
    assert sse.last("message_end")["content"] == "Réponse"
    question, answer = await alice.messages(conversation)
    assert (question["content"], answer["content"]) == ("Question", "Réponse")

    feedback = await alice.client.post(
        f"/messages/{answer['id']}/feedback", json={"rating": "down", "comment": f"fa{NUL}ux"}
    )
    assert feedback.status_code == 204
    # Nothing is left of these two.
    assert (await alice.send(conversation, NUL)).status == 422
    empty = await alice.client.patch(f"/conversations/{conversation}", json={"title": NUL})
    assert empty.status_code == 422


async def test_what_the_model_writes_is_stored_whatever_it_contains(alice, script, services):
    def read(data, mime_type, schema):
        return InvoiceFields(seller_name=f"Fictif{NUL} SARL", invoice_number="F\ud800-1")

    file = (await alice.upload(INVOICE)).json()["id"]
    odd = {"amount": "1", "basis": "HT", "rate_percent": "50", "extra": f"a{NUL}b"}
    script(
        FakeTurn("", [("extract_invoice_data", {"file_id": file}), ("calculate_vat", odd)]),
        f"Lu{NUL}.\ud800",
        document=read,
    )
    sse = await alice.send(await alice.conversation(), "Lis", [file])
    final = sse.last("message_end")
    assert final["content"] == "Lu."
    assert final["attachments"][0]["data"]["seller_name"] == "Fictif SARL"
    assert final["attachments"][0]["data"]["invoice_number"] == "F-1"
    async with services.session_factory() as db:
        recorded = (await db.scalars(select(ToolExecution).order_by(ToolExecution.seq))).all()
    assert [r.arguments.get("extra") for r in recorded] == [None, "ab"]


# --- files --------------------------------------------------------------------------------------


async def test_storage_failures_are_a_503_and_lose_nothing(alice, services, script, monkeypatch):
    file = (await alice.upload(INVOICE)).json()["id"]
    conversation = await alice.conversation()
    script("ok")
    await alice.send(conversation, "x", [file])

    monkeypatch.setattr(services.storage, "put", broken_storage)
    refused = await alice.upload(INVOICE)
    assert (refused.status_code, error_code(refused)) == (503, "storage_unavailable")

    monkeypatch.setattr(services.storage, "delete", broken_storage)
    for url in (f"/files/{file}", f"/conversations/{conversation}"):
        refused = await alice.client.delete(url)
        assert (refused.status_code, error_code(refused)) == (503, "storage_unavailable")
        # Still there: the deletion can be asked again.
        assert (await alice.client.get(url)).status_code == 200

    monkeypatch.undo()
    assert (await alice.client.delete(f"/conversations/{conversation}")).status_code == 204


async def test_local_storage_reports_failures_as_storage_errors(tmp_path):
    (tmp_path / "blocked").write_text("a file where a folder is needed")
    storage = LocalStorage(tmp_path)
    try:
        await storage.put("blocked/x.pdf", b"x", "application/pdf")
    except StorageError:
        return
    raise AssertionError("expected a StorageError")


async def test_no_object_is_left_when_the_row_cannot_be_written(alice, settings, monkeypatch):
    async def fail(self, **values):
        raise RuntimeError("database gone")

    monkeypatch.setattr(FileRepo, "create", fail)
    assert (await alice.upload(INVOICE)).status_code == 500
    assert stored(settings) == []


async def test_a_file_attached_twice_counts_once(alice, script):
    file = (await alice.upload(INVOICE)).json()["id"]
    conversation = await alice.conversation()
    script("ok")
    assert (await alice.send(conversation, "x", [file, file])).status == 200
    question = (await alice.messages(conversation))[0]
    assert [a["file_id"] for a in question["attachments"]] == [file]


async def test_an_oversized_upload_without_a_declared_length_is_a_413(alice):
    head = b'--b\r\nContent-Disposition: form-data; name="file"; filename="f.pdf"\r\n\r\n%PDF-'

    async def body():
        yield head
        for _ in range(12):
            yield b"0" * (1024 * 1024)
        yield b"\r\n--b--\r\n"

    refused = await alice.client.post(
        "/files", content=body(), headers={"Content-Type": "multipart/form-data; boundary=b"}
    )
    assert (refused.status_code, error_code(refused)) == (413, "file_too_large")


async def test_storage_quota_is_per_account(alice, bob, services):
    services.settings.user_storage_mb = 1
    noise = io.BytesIO()
    Image.frombytes("RGB", (450, 450), os.urandom(450 * 450 * 3)).save(noise, "PNG")
    assert 500_000 < noise.tell() < 1_000_000

    first = await alice.upload(noise.getvalue(), "a.png")
    assert first.status_code == 201
    refused = await alice.upload(noise.getvalue(), "b.png")
    assert (refused.status_code, error_code(refused)) == (413, "storage_quota_reached")
    assert (await bob.upload(noise.getvalue(), "c.png")).status_code == 201

    await alice.client.delete(f"/files/{first.json()['id']}")
    assert (await alice.upload(noise.getvalue(), "b.png")).status_code == 201


# --- deleting a conversation --------------------------------------------------------------------


async def test_deleting_a_conversation_deletes_its_files(alice, services, settings):
    services.rules = load_rules(allow_unverified=True)
    services.llm = FakeLLM()  # reads the synthetic invoice and writes the report
    shared = (await alice.upload(INVOICE)).json()["id"]
    own = (await alice.upload(INVOICE)).json()["id"]
    kept, deleted = await alice.conversation(), await alice.conversation()
    await alice.send(kept, "Vérifie cette facture", [shared])
    await alice.send(deleted, "Vérifie ces factures", [shared, own])
    sse = await alice.send(deleted, "Je confirme. Fais le rapport PDF.")
    [report] = [a for a in sse.last("message_end")["attachments"] if a["kind"] == "report"]
    assert len(stored(settings)) == 3

    assert (await alice.client.delete(f"/conversations/{deleted}")).status_code == 204
    assert (await alice.client.get(f"/files/{own}")).status_code == 404
    assert (await alice.client.get(f"/files/{report['file_id']}")).status_code == 404
    # Attached in another conversation too: it stays.
    assert (await alice.client.get(f"/files/{shared}/download")).status_code == 200
    assert len(stored(settings)) == 1
    async with services.session_factory() as db:
        left = await db.scalar(
            select(func.count()).select_from(Extraction).where(Extraction.file_id == uuid.UUID(own))
        )
    assert left == 0
    [attachment] = (await alice.messages(kept))[1]["attachments"]
    assert attachment["data"]["invoice_number"] == sample_invoice().number


async def test_deleting_a_conversation_stops_its_answer(alice, script, app):
    script(FakeTurn("mot " * 500, delay=0.01))
    conversation = await alice.conversation()
    turns = app.state.turns
    stream = await turns.start(uuid.UUID(alice.id), uuid.UUID(conversation), "question", [])
    await anext(stream)
    assert (await alice.client.delete(f"/conversations/{conversation}")).status_code == 204
    assert turns._busy == {}
    rest = [event async for event in stream]
    assert '"code": "client_disconnected"' in rest[-1]


async def test_the_response_ends_even_if_the_turn_is_cancelled_at_the_end(
    alice, script, monkeypatch
):
    async def cancelled(*_args, **_kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(TurnService, "_store_answer", cancelled)
    script("réponse")
    sse = await alice.send(await alice.conversation(), "x")  # used to wait for ever
    assert sse.names() == ["message_start", "delta"]


# --- sign-in throttling -------------------------------------------------------------------------


async def test_a_forged_forwarded_address_does_not_escape_throttling(alice, services):
    services.settings.registration_mode = "invite"
    services.settings.invite_code = SecretStr("le-bon-code")
    for i in range(40):
        forged = {"X-Forwarded-For": f"198.51.100.{i}", "X-Real-IP": f"198.51.100.{i}"}
        body = {"email": f"n{i}@example.com", "password": PASSWORD, "invite_code": "faux"}
        refused = await alice.client.post("/auth/register", json=body, headers=forged)
        assert refused.status_code == 403
    body["invite_code"] = "le-bon-code"
    blocked = await alice.client.post(
        "/auth/register", json=body, headers={"X-Forwarded-For": "203.0.113.9"}
    )
    assert (blocked.status_code, error_code(blocked)) == (429, "too_many_attempts")


async def test_the_configured_header_gives_the_address(alice, services):
    services.settings.registration_mode = "invite"
    services.settings.invite_code = SecretStr("le-bon-code")
    services.settings.client_ip_header = "X-Real-IP"

    async def attempt(address: str) -> int:
        body = {"email": "n@example.com", "password": PASSWORD, "invite_code": "faux"}
        response = await alice.client.post(
            "/auth/register", json=body, headers={"X-Real-IP": address}
        )
        return response.status_code

    assert [await attempt("203.0.113.7") for _ in range(41)] == [403] * 40 + [429]
    assert await attempt("203.0.113.8") == 403


# --- the search index ---------------------------------------------------------------------------


async def test_source_lookup_without_an_index(alice, services, monkeypatch):
    assert (await alice.client.get(f"/sources/{uuid.uuid4()}")).status_code == 404
    monkeypatch.setattr(services.index, "get", unreachable)
    failed = await alice.client.get(f"/sources/{uuid.uuid4()}")
    assert (failed.status_code, error_code(failed)) == (503, "search_unavailable")


async def test_an_unreachable_index_is_reported_as_an_outage(alice, script, corpus, monkeypatch):
    monkeypatch.setattr(corpus.index, "hybrid_search", unreachable)
    monkeypatch.setattr(corpus.index, "article", unreachable)
    calls = [("search_fiscal_law", {"query": "taxe"}), ("get_article", {"article_number": "9001"})]
    llm = script(FakeTurn("", calls), "fin")
    await alice.send(await alice.conversation(), "x")
    told = [p.function_response.response["error"]["code"] for p in llm.requests[-1][-1].parts]
    assert told == ["search_unavailable", "search_unavailable"]


async def test_no_redirect_for_a_trailing_slash(alice):
    unknown = await alice.client.get("/conversations/")
    assert unknown.status_code == 404
    assert unknown.json() == {"error": {"code": "not_found", "message": "Adresse inconnue."}}


async def test_an_unreadable_body_is_a_400_in_french(alice):
    refused = await alice.client.post(
        "/files", content=b"not multipart", headers={"Content-Type": "multipart/form-data"}
    )
    assert (refused.status_code, refused.json()["error"]["message"]) == (400, "Requête illisible.")


async def test_an_unreachable_database_is_a_503(alice, services, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise ConnectionRefusedError("unreachable")

    monkeypatch.setattr(services, "session_factory", refuse)
    failed = await alice.client.get("/conversations")
    assert (failed.status_code, error_code(failed)) == (503, "service_unavailable")
