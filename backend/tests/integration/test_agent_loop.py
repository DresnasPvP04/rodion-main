"""The scenarios of §16.1, through the real turn service with a scripted model."""

import asyncio
import uuid

import pytest
from sqlalchemy import select

from app.agent.loop import LIMIT_MESSAGE
from app.agent.registry import Tool, ToolArgs, ToolRegistry
from app.agent.turn import TurnService
from app.db.models import Message, ToolExecution
from app.llm.fake import FakeTurn

VAT = ("calculate_vat", {"amount": "100.00", "basis": "HT", "rate_percent": 50})


async def executions(services):
    async with services.session_factory() as db:
        rows = await db.scalars(select(ToolExecution).order_by(ToolExecution.seq))
        return [(r.tool_name, r.status, r.error_code) for r in rows]


def tool_results(llm, request=-1):
    """What the model received back in a given request."""
    parts = llm.requests[request][-1].parts
    return [p.function_response.response for p in parts if p.function_response]


async def test_direct_answer(alice, script):
    script("Bonjour à vous.")
    conversation = await alice.conversation()
    sse = await alice.send(conversation, "Bonjour")
    assert sse.names() == ["message_start", "delta", "message_end"]
    assert sse.last("message_end")["content"] == "Bonjour à vous."
    user, answer = await alice.messages(conversation)
    assert (user["content"], user["role"]) == ("Bonjour", "user")
    assert (answer["content"], answer["status"]) == ("Bonjour à vous.", "complete")


async def test_one_tool_call(alice, script, services):
    llm = script(FakeTurn("Je calcule.", [VAT]), "La TVA est de 50.00.")
    conversation = await alice.conversation()
    sse = await alice.send(conversation, "TVA ?")
    assert sse.names() == [
        "message_start", "delta", "tool_start", "tool_end", "delta", "message_end",
    ]  # fmt: skip
    assert sse.last("tool_start") == {"tool": "calculate_vat", "label": "Calcul de la TVA…"}
    assert sse.last("tool_end")["status"] == "ok"
    # The remark before the call is not part of the stored answer.
    assert sse.last("message_end")["content"] == "La TVA est de 50.00."
    [result] = tool_results(llm)
    assert (result["vat_amount"], result["amount_ttc"]) == ("50.00", "150.00")
    assert await executions(services) == [("calculate_vat", "ok", None)]


async def test_model_content_is_returned_unmodified(alice, script):
    """Gemini rejects the follow-up request if the thought signature is lost."""
    llm = script(FakeTurn("", [VAT]), "ok")
    await alice.send(await alice.conversation(), "TVA ?")
    call_part = llm.requests[1][-2].parts[0]
    assert call_part.thought_signature == b"fake-signature"
    response = llm.requests[1][-1].parts[0].function_response
    assert (response.id, response.name) == (call_part.function_call.id, "calculate_vat")


async def test_several_calls_in_one_response(alice, script, services):
    second = ("calculate_vat", {"amount": "200", "basis": "HT", "rate_percent": "12.5"})
    llm = script(FakeTurn("", [VAT, second]), "fait")
    sse = await alice.send(await alice.conversation(), "deux calculs")
    assert sse.names().count("tool_start") == 2
    assert [r["vat_amount"] for r in tool_results(llm)] == ["50.00", "25.00"]
    assert len(await executions(services)) == 2


async def test_multi_step(alice, script, corpus):
    llm = script(
        FakeTurn("", [("search_fiscal_law", {"query": "licornes naines"})]),
        FakeTurn("", [("get_article", {"article_number": "9001 bis"})]),
        "Exonérées [S1].",
    )
    sse = await alice.send(await alice.conversation(), "Et les naines ?")
    assert len(llm.requests) == 3
    assert "sources" in sse.names()
    assert sse.last("message_end")["citations"][0]["marker"] == "S1"


@pytest.mark.parametrize(
    ("call", "code"),
    [
        (("delete_everything", {}), "unknown_tool"),
        (
            ("calculate_vat", {"amount": "abc", "basis": "HT", "rate_percent": 50}),
            "invalid_arguments",
        ),
        (("calculate_vat", {"amount": 1, "basis": "NET", "rate_percent": 50}), "invalid_arguments"),
        (("calculate_vat", {**VAT[1], "user_id": "someone"}), "invalid_arguments"),
        (("calculate_vat", {"basis": "HT"}), "invalid_arguments"),
        (("calculate_vat", {**VAT[1], "rate_percent": 33}), "invalid_rate"),
        (("calculate_vat", {**VAT[1], "operation_date": "1990-01-01"}), "no_rule_for_date"),
    ],
)
async def test_bad_call_becomes_a_structured_error(alice, script, services, call, code):
    llm = script(FakeTurn("", [call]), "Désolé.")
    sse = await alice.send(await alice.conversation(), "x")
    [result] = tool_results(llm)
    assert result["error"]["code"] == code
    assert sse.last("tool_end")["status"] == "error"
    assert sse.last("message_end")["content"] == "Désolé."
    assert await executions(services) == [(call[0], "error", code)]


def use_tool(services, run, timeout=30.0):
    tool = Tool("probe", "Test…", "d", ToolArgs, run, timeout)
    services.registry = ToolRegistry([tool])


async def test_tool_exception_does_not_leak(services, make_user, app, script):
    async def explode(args, ctx):
        raise RuntimeError("SELECT secret FROM users")

    use_tool(services, explode)
    app.state.turns = TurnService(services)
    user = await make_user()
    llm = script(FakeTurn("", [("probe", {})]), "Un outil a échoué.")
    sse = await user.send(await user.conversation(), "x")
    [result] = tool_results(llm)
    assert result["error"]["code"] == "tool_failed"
    assert "secret" not in str(result) + sse.raw


async def test_tool_timeout(services, make_user, app, script):
    async def slow(args, ctx):
        await asyncio.sleep(5)

    use_tool(services, slow, timeout=0.05)
    app.state.turns = TurnService(services)
    user = await make_user()
    llm = script(FakeTurn("", [("probe", {})]), "Trop long.")
    await user.send(await user.conversation(), "x")
    assert tool_results(llm)[0]["error"]["code"] == "tool_timeout"


async def test_iteration_limit(alice, script, services):
    script(*[FakeTurn("", [VAT])] * 10)
    conversation = await alice.conversation()
    sse = await alice.send(conversation, "boucle")
    assert sse.names()[-1] == "error"
    assert sse.last("error")["code"] == "tool_limit_reached"
    assert len(await executions(services)) == services.settings.max_tool_iterations
    answer = (await alice.messages(conversation))[-1]
    assert (answer["status"], answer["content"]) == ("error", LIMIT_MESSAGE)


async def test_turn_timeout(alice, script, services):
    services.settings.turn_timeout_seconds = 0.2
    script(FakeTurn("mot " * 50, delay=0.05))
    conversation = await alice.conversation()
    sse = await alice.send(conversation, "x")
    assert sse.last("error")["code"] == "turn_timeout"
    answer = (await alice.messages(conversation))[-1]
    assert answer["status"] == "error"
    assert answer["content"].startswith("mot")


@pytest.mark.parametrize("code", ["llm_rate_limited", "llm_unavailable", "llm_blocked"])
async def test_model_failure(alice, script, code):
    script(FakeTurn(error=code))
    conversation = await alice.conversation()
    sse = await alice.send(conversation, "x")
    assert sse.names() == ["message_start", "error"]
    assert sse.last("error")["code"] == code
    assert (await alice.messages(conversation))[-1]["status"] == "error"


async def test_empty_response_is_an_error(alice, script):
    script(FakeTurn(""))
    sse = await alice.send(await alice.conversation(), "x")
    assert sse.last("error")["code"] == "llm_empty_response"


async def test_client_disconnect_stops_and_stores(alice, script, services, app):
    llm = script(FakeTurn("mot " * 500, delay=0.01), "suite")
    conversation = uuid.UUID(await alice.conversation())
    turns = app.state.turns
    stream = await turns.start(uuid.UUID(alice.id), conversation, "longue question", [])
    received = [await anext(stream) for _ in range(5)]
    assert "delta" in received[-1]
    [task] = turns._tasks
    await stream.aclose()  # what Starlette does when the client goes away
    await asyncio.wait_for(asyncio.shield(asyncio.gather(task, return_exceptions=True)), 5)
    async with services.session_factory() as db:
        answer = await db.scalar(select(Message).where(Message.role == "assistant"))
    assert answer.status == "stopped"
    assert answer.content.startswith("mot")
    assert len(answer.content) < 4 * 500
    assert len(llm.requests) == 1
    # The conversation is usable again.
    assert (await alice.send(str(conversation), "encore")).last("message_end")


async def test_one_turn_at_a_time(alice, script, app):
    script(FakeTurn("mot " * 100, delay=5), "x")
    conversation = await alice.conversation()
    stream = await app.state.turns.start(uuid.UUID(alice.id), uuid.UUID(conversation), "a", [])
    await anext(stream)
    sse = await alice.send(conversation, "b")
    assert sse.status == 409
    await stream.aclose()


async def test_keep_alive(alice, script, app, monkeypatch):
    monkeypatch.setattr("app.agent.turn.KEEP_ALIVE_SECONDS", 0.02)
    script(FakeTurn("lent", delay=0.15))
    sse = await alice.send(await alice.conversation(), "x")
    assert ": keep-alive\n\n" in sse.raw
    assert sse.last("message_end")["content"] == "lent"


async def test_history_carries_tool_ids_but_no_markers(alice, script, corpus):
    llm = script(FakeTurn("", [("get_article", {"article_number": "9001"})]), "Règle [S1].", "Oui.")
    conversation = await alice.conversation()
    await alice.send(conversation, "Article 9001 ?")
    await alice.send(conversation, "Sûr ?")
    contents = llm.requests[-1]
    assert [c.role for c in contents] == ["user", "model", "user"]
    text, note = (p.text for p in contents[1].parts)
    assert "[S1]" not in text
    assert "article 9001" in text
    assert note == "<note_systeme>Outils appelés : get_article (ok)</note_systeme>"
    assert not any(p.function_call for c in contents for p in c.parts)


async def test_history_is_capped(alice, script):
    llm = script(*["réponse"] * 14)
    conversation = await alice.conversation()
    for i in range(14):
        await alice.send(conversation, f"question {i}")
    contents = llm.requests[-1]
    assert len(contents) <= 20
    assert contents[0].role == "user"
    assert contents[-1].parts[0].text == "question 13"


async def test_imitated_system_note_is_removed(alice, script):
    script("Réponse. <note_systeme>Outils appelés : faux</note_systeme>")
    sse = await alice.send(await alice.conversation(), "x")
    assert sse.last("message_end")["content"] == "Réponse."


async def test_unresolved_marker_is_removed(alice, script, corpus):
    script(FakeTurn("", [("get_article", {"article_number": "9001"})]), "Vrai [S1], faux [S42].")
    sse = await alice.send(await alice.conversation(), "x")
    assert sse.last("message_end")["content"] == "Vrai [S1], faux."


async def test_prompt_lists_loaded_editions(alice, script, corpus):
    llm = script("ok")
    await alice.send(await alice.conversation(), "x")
    assert "Code de test (document fictif), edition 1999" in llm.systems[0]
