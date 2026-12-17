"""GeminiClient against a local stand-in for the HTTP API."""

import json

import httpx
import pytest
from google import genai
from google.genai import errors, types
from pydantic import BaseModel

from app.llm import gemini
from app.llm.base import LLMError
from app.llm.gemini import GeminiClient


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    async def instantly(seconds: float) -> None:
        return None

    monkeypatch.setattr(gemini, "backoff", instantly)


@pytest.fixture
def client():
    return GeminiClient("k", "m")


def connect(client, *responses):
    """Serve the given responses in order; returns the list of received request bodies."""
    received: list[dict] = []
    queue = list(responses)

    def handle(request: httpx.Request) -> httpx.Response:
        received.append(json.loads(request.content))
        return queue.pop(0)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    client.client = genai.Client(
        api_key="test", http_options=types.HttpOptions(httpx_async_client=http)
    )
    return received


def sse(*chunks):
    body = "".join(f"data: {json.dumps(c)}\r\n\r\n" for c in chunks)
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


def chunk(*parts, finish=None):
    candidate = {"content": {"role": "model", "parts": list(parts)}}
    if finish:
        candidate["finishReason"] = finish
    usage = {"promptTokenCount": 10, "candidatesTokenCount": 3, "thoughtsTokenCount": 4}
    return {"candidates": [candidate], "usageMetadata": usage}


def failure(status):
    return httpx.Response(status, json={"error": {"code": status, "message": "x", "status": "x"}})


QUESTION = types.Content(role="user", parts=[types.Part(text="q")])


async def run(client, *contents):
    tool = types.FunctionDeclaration(name="t", description="d")
    chunks = [
        c async for c in client.stream(system="s", contents=contents or [QUESTION], tools=[tool])
    ]
    return "".join(c.text for c in chunks if c.text), chunks[-1].response


async def test_text_thoughts_calls_and_usage(client):
    call = {
        "functionCall": {"id": "c1", "name": "t", "args": {"a": 1}},
        "thoughtSignature": "c2ln",
    }
    received = connect(
        client,
        sse(
            chunk({"text": "raisonnement", "thought": True}),
            chunk({"text": "Bon"}),
            chunk({"text": "jour"}),
            chunk(call, finish="STOP"),
        ),
    )
    text, response = await run(client)
    assert text == "Bonjour"  # thoughts are not shown
    assert response.function_calls[0].args == {"a": 1}
    assert (response.usage.input_tokens, response.usage.output_tokens) == (10, 7)
    assert response.content.parts[-1].thought_signature == b"sig"
    assert received[0]["systemInstruction"]["parts"][0]["text"] == "s"

    # The signature goes back as it came.
    received = connect(client, sse(chunk({"text": "ok"}, finish="STOP")))
    await run(client, QUESTION, response.content)
    sent = received[0]["contents"][1]["parts"][-1]
    assert sent["thoughtSignature"] == "c2ln"
    assert sent["functionCall"]["id"] == "c1"


async def test_retry_then_success(client):
    received = connect(
        client, failure(503), failure(429), sse(chunk({"text": "ok"}, finish="STOP"))
    )
    assert (await run(client))[0] == "ok"
    assert len(received) == 3


@pytest.mark.parametrize(
    ("status", "code", "requests"),
    [(429, "llm_rate_limited", 4), (500, "llm_unavailable", 4), (400, "llm_error", 1)],
)
async def test_failures(client, status, code, requests):
    received = connect(client, *[failure(status)] * 4)
    with pytest.raises(LLMError) as error:
        await run(client)
    assert error.value.code == code
    assert len(received) == requests


def quota_error(delay: str) -> errors.ClientError:
    info = {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}
    return errors.ClientError(429, {"error": {"code": 429, "details": [{}, info]}})


def test_a_rate_limit_waits_as_long_as_the_api_asks():
    assert gemini.retry_wait(quota_error("12.7s"), 0) == pytest.approx(13.7)
    assert gemini.retry_wait(quota_error("12s"), gemini.MAX_RETRIES) is None
    # A wait of hours means a daily quota: retrying within the request is pointless.
    assert gemini.retry_wait(quota_error("40000s"), 0) is None
    assert gemini.to_llm_error(quota_error("40000s")).code == "llm_quota_exhausted"
    assert gemini.to_llm_error(quota_error("12s")).code == "llm_rate_limited"
    assert 1 <= gemini.retry_wait(errors.ServerError(503, {}), 0) < 2
    assert gemini.retry_wait(errors.ClientError(400, {}), 0) is None


@pytest.mark.parametrize(
    "body",
    [{"promptFeedback": {"blockReason": "SAFETY"}}, chunk({"text": "a"}, finish="SAFETY")],
    ids=["prompt", "answer"],
)
async def test_blocked(client, body):
    connect(client, sse(body))
    with pytest.raises(LLMError) as error:
        await run(client)
    assert error.value.code == "llm_blocked"


class Fields(BaseModel):
    name: str | None = None


async def test_structured_output(client):
    received = connect(client, httpx.Response(200, json=chunk({"text": '{"name": null}'})))
    result = await client.read_document(
        instruction="i", data=b"%PDF-", mime_type="application/pdf", schema=Fields
    )
    assert result == Fields(name=None)
    assert received[0]["generationConfig"]["responseMimeType"] == "application/json"
    document = received[0]["contents"][0]["parts"][0]["inlineData"]
    # The SDK writes this one key in snake case; the API's JSON parser accepts both.
    assert document.get("mimeType", document.get("mime_type")) == "application/pdf"


async def test_invalid_structured_output(client):
    connect(client, httpx.Response(200, json=chunk({"text": "pas du json"})))
    with pytest.raises(LLMError) as error:
        await client.read_document(instruction="i", data=b"x", mime_type="image/png", schema=Fields)
    assert error.value.code == "llm_invalid_output"
