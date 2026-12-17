import io
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import jwt
import pymupdf
import pytest
from PIL import Image

from app.core.config import ConfigError, Settings, load_settings
from app.core.logging import JsonFormatter
from app.fixtures import blank_pdf, invoice_pdf, sample_invoice
from app.llm.fake import FakeLLM
from app.main import create_app
from tests.conftest import PASSWORD


def error_code(response: httpx.Response) -> str:
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message"}
    return body["error"]["code"]


# --- accounts -----------------------------------------------------------------------------------


async def test_register_login_me(make_user):
    user = await make_user("Someone@Example.com")
    me = (await user.client.get("/auth/me")).json()
    assert me["id"] == user.id
    assert me["role"] == "user"
    login = await user.client.post(
        "/auth/login", json={"email": "someone@example.com", "password": PASSWORD}
    )
    assert login.status_code == 200
    assert login.json()["user"]["id"] == user.id


async def test_email_is_unique_whatever_the_case(make_user):
    user = await make_user("a@example.com")
    again = await user.client.post(
        "/auth/register", json={"email": "A@EXAMPLE.com", "password": PASSWORD}
    )
    assert (again.status_code, error_code(again)) == (409, "email_taken")


async def test_wrong_credentials_do_not_reveal_accounts(alice):
    wrong = await alice.client.post("/auth/login", json={"email": alice.email, "password": "x"})
    unknown = await alice.client.post(
        "/auth/login", json={"email": "nobody@example.com", "password": "x"}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


async def test_login_is_throttled(alice):
    attempt = {"email": alice.email, "password": "wrong"}
    for _ in range(8):
        assert (await alice.client.post("/auth/login", json=attempt)).status_code == 401
    attempt["password"] = PASSWORD
    blocked = await alice.client.post("/auth/login", json=attempt)
    assert (blocked.status_code, error_code(blocked)) == (429, "too_many_attempts")


async def test_bad_tokens(alice, settings):
    def token(secret: str, **claims: object) -> str:
        base = {"sub": alice.id, "exp": datetime.now(UTC) + timedelta(hours=1)}
        return jwt.encode(base | claims, secret, "HS256")

    secret = settings.jwt_secret.get_secret_value()
    unsigned = jwt.encode({"sub": alice.id, "exp": 9999999999}, "", "none")
    expired = token(secret, exp=datetime.now(UTC) - timedelta(minutes=5))
    for bad in ("x", token("another-secret-another-secret-00"), unsigned, expired):
        response = await alice.client.get("/auth/me", headers={"Authorization": f"Bearer {bad}"})
        assert (response.status_code, error_code(response)) == (401, "unauthorized")


async def test_registration_modes(services, make_user):
    user = await make_user()
    form = {"email": "new@example.com", "password": PASSWORD}
    services.settings.registration_mode = "closed"
    closed = await user.client.post("/auth/register", json=form)
    assert (closed.status_code, error_code(closed)) == (403, "registration_closed")
    services.settings.registration_mode = "invite"
    services.settings.invite_code = type(services.settings.jwt_secret)("the-code")
    for code in (None, "", "other"):
        refused = await user.client.post("/auth/register", json=form | {"invite_code": code})
        assert error_code(refused) == "invalid_invite_code"
    accepted = await user.client.post("/auth/register", json=form | {"invite_code": "the-code"})
    assert accepted.status_code == 201


# --- conversations ------------------------------------------------------------------------------


async def test_conversation_lifecycle(alice, script):
    script("Réponse.")
    conversation = await alice.conversation()
    await alice.send(conversation, "Une première question")
    [listed] = (await alice.client.get("/conversations")).json()
    assert listed["title"] == "Une première question"
    renamed = await alice.client.patch(f"/conversations/{conversation}", json={"title": "Nouveau"})
    assert renamed.json()["title"] == "Nouveau"
    assert (await alice.client.delete(f"/conversations/{conversation}")).status_code == 204
    assert (await alice.client.get("/conversations")).json() == []


async def test_daily_limit_survives_deletion(alice, script, services):
    services.settings.daily_message_limit = 2
    script("a", "b", "c")
    conversation = await alice.conversation()
    await alice.send(conversation, "1")
    await alice.send(conversation, "2")
    await alice.client.delete(f"/conversations/{conversation}")
    response = await alice.client.post(
        f"/conversations/{await alice.conversation()}/messages", json={"content": "3"}
    )
    assert (response.status_code, error_code(response)) == (429, "daily_limit_reached")
    assert "2 messages" in response.json()["error"]["message"]


@pytest.mark.parametrize("content", ["", "   ", "x" * 8001])
async def test_message_validation(alice, content):
    response = await alice.client.post(
        f"/conversations/{await alice.conversation()}/messages", json={"content": content}
    )
    assert (response.status_code, error_code(response)) == (422, "validation_error")


async def test_feedback(alice, script):
    script("Réponse.")
    conversation = await alice.conversation()
    await alice.send(conversation, "x")
    question, answer = await alice.messages(conversation)
    url = f"/messages/{answer['id']}/feedback"
    assert (await alice.client.post(url, json={"rating": "down"})).status_code == 204
    changed = {"rating": "up", "comment": "utile"}
    assert (await alice.client.post(url, json=changed)).status_code == 204
    assert (await alice.messages(conversation))[1]["feedback"] == "up"
    on_question = await alice.client.post(f"/messages/{question['id']}/feedback", json=changed)
    assert on_question.status_code == 404


# --- isolation between users --------------------------------------------------------------------


async def test_other_users_resources_do_not_exist(alice, bob, script):
    script("Réponse d'Alice.")
    conversation = await alice.conversation()
    await alice.send(conversation, "Question privée")
    answer = (await alice.messages(conversation))[1]["id"]
    file = (await alice.upload(invoice_pdf(sample_invoice()))).json()["id"]
    own = await bob.conversation()

    attempts = [
        ("GET", f"/conversations/{conversation}", None),
        ("PATCH", f"/conversations/{conversation}", {"title": "pris"}),
        ("DELETE", f"/conversations/{conversation}", None),
        ("POST", f"/conversations/{conversation}/messages", {"content": "x"}),
        ("POST", f"/messages/{answer}/feedback", {"rating": "up"}),
        ("GET", f"/files/{file}", None),
        ("GET", f"/files/{file}/download", None),
        ("DELETE", f"/files/{file}", None),
        ("POST", f"/conversations/{own}/messages", {"content": "x", "attachment_ids": [file]}),
    ]
    for method, url, body in attempts:
        response = await bob.client.request(method, url, json=body)
        assert (response.status_code, error_code(response)) == (404, "not_found"), (method, url)
    assert len((await bob.client.get("/conversations")).json()) == 1

    # Nothing changed for the owner.
    assert len(await alice.messages(conversation)) == 2
    assert (await alice.client.get(f"/files/{file}/download")).status_code == 200


async def test_everything_else_needs_a_token(app):
    anonymous = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x")
    public = {"/health", "/ready", "/auth/login", "/auth/register"}
    checked = 0
    for path, operations in app.openapi()["paths"].items():
        if path in public:
            continue
        url = path
        for name in ("conversation_id", "file_id", "message_id", "chunk_id"):
            url = url.replace(f"{{{name}}}", "00000000-0000-0000-0000-000000000000")
        for method in operations:
            response = await anonymous.request(method, url, json={})
            assert response.status_code == 401, (method, path)
            checked += 1
    await anonymous.aclose()
    assert checked >= 13


# --- uploads ------------------------------------------------------------------------------------


def image(kind: str) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(out, kind)
    return out.getvalue()


def encrypted_pdf() -> bytes:
    with pymupdf.open(stream=blank_pdf(1), filetype="pdf") as document:
        return document.tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="secret"
        )


async def test_upload_and_download(alice):
    data = invoice_pdf(sample_invoice())
    created = (await alice.upload(data, "../../Facture été.exe")).json()
    assert created["filename"] == "Facture été.pdf"
    assert created["size_bytes"] == len(data)
    response = await alice.client.get(f"/files/{created['id']}/download")
    assert response.content == data
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("attachment;")
    for kind, mime in (("PNG", "image/png"), ("JPEG", "image/jpeg")):
        assert (await alice.upload(image(kind), "x.pdf")).json()["mime_type"] == mime


@pytest.mark.parametrize(
    ("data", "status", "code"),
    [
        (b"MZ" + b"\0" * 100, 415, "unsupported_file_type"),
        (b"", 415, "unsupported_file_type"),
        (b"<html><script>alert(1)</script></html>", 415, "unsupported_file_type"),
        (b"%PDF-1.7 broken", 422, "unreadable_file"),
        (image("PNG")[:60], 422, "unreadable_file"),
        (encrypted_pdf(), 422, "unreadable_file"),
        (blank_pdf(11), 422, "too_many_pages"),
        (b"%PDF-" + b"0" * (10 * 1024 * 1024), 413, "file_too_large"),
        (b"%PDF-" + b"0" * (11 * 1024 * 1024), 413, "file_too_large"),
    ],
    ids=["exe", "empty", "html", "broken", "cut", "encrypted", "pages", "over", "far-over"],
)
async def test_rejected_uploads(alice, data, status, code):
    response = await alice.upload(data)
    assert (response.status_code, error_code(response)) == (status, code)


async def test_ten_pages_are_accepted(alice):
    assert (await alice.upload(blank_pdf(10))).status_code == 201


async def test_deleting_a_file_removes_object_and_extraction(alice, services, settings):
    def stored() -> list[Path]:
        return [p for p in Path(settings.local_storage_path).rglob("*") if p.is_file()]

    services.llm = FakeLLM()  # the keyword model reads synthetic invoices
    file = (await alice.upload(invoice_pdf(sample_invoice()))).json()["id"]
    conversation = await alice.conversation()
    await alice.send(conversation, "Vérifie", [file])
    assert len(stored()) == 1
    assert (await alice.client.delete(f"/files/{file}")).status_code == 204
    assert stored() == []
    [attachment] = (await alice.messages(conversation))[1]["attachments"]
    assert attachment["kind"] == "extraction"
    assert attachment["data"] is None


# --- transport ----------------------------------------------------------------------------------


async def test_health_ready_and_failure(alice, services):
    assert (await alice.client.get("/health")).json() == {"status": "ok"}
    ready = await alice.client.get("/ready")
    assert ready.status_code == 200
    assert ready.json()["checks"] == {"postgresql": "up", "qdrant": "up"}

    async def down() -> None:
        raise OSError("unreachable")

    services.index.ping = down
    failed = await alice.client.get("/ready")
    assert failed.status_code == 503
    assert failed.json()["checks"] == {"postgresql": "up", "qdrant": "down"}


async def test_cors_allows_only_the_frontend(alice):
    async def preflight(origin: str) -> httpx.Response:
        return await alice.client.options(
            "/conversations",
            headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
        )

    allowed = await preflight("http://app.test")
    assert allowed.headers["access-control-allow-origin"] == "http://app.test"
    refused = await preflight("https://evil.test")
    assert "access-control-allow-origin" not in refused.headers


async def test_security_headers_and_error_shape(alice):
    missing = await alice.client.get("/nothing-here")
    assert (missing.status_code, error_code(missing)) == (404, "not_found")
    assert missing.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'none'" in missing.headers["content-security-policy"]
    malformed = await alice.client.get("/conversations/not-a-uuid")
    assert (malformed.status_code, error_code(malformed)) == (422, "validation_error")


async def test_unexpected_error_does_not_leak(alice, monkeypatch):
    def explode(*_: object) -> None:
        raise RuntimeError("postgresql://user:password@host")

    monkeypatch.setattr("app.api.conversations.ConversationRepo", explode)
    response = await alice.client.get("/conversations")
    assert (response.status_code, error_code(response)) == (500, "internal_error")
    assert "password" not in response.text


async def test_logs_hold_no_content(alice, services, caplog):
    """§13: no message text, document content or secrets in the logs of a full session."""
    services.llm = FakeLLM()
    caplog.set_level(logging.DEBUG)
    file = (await alice.upload(invoice_pdf(sample_invoice()), "nom-secret.pdf")).json()["id"]
    conversation = await alice.conversation()
    await alice.send(conversation, "Question très confidentielle", [file])
    await alice.client.post("/auth/login", json={"email": alice.email, "password": "mauvais-mdp"})
    logs = "\n".join(JsonFormatter().format(r) for r in caplog.records if r.name.startswith("app"))
    token = alice.client.headers["authorization"].split()[1]
    for secret in ("confidentielle", "Fictive Alpha", "nom-secret", "FICTIF-0001", PASSWORD,
                   "mauvais-mdp", token, alice.email):  # fmt: skip
        assert secret not in logs
    assert '"msg": "turn"' in logs
    for line in logs.splitlines():
        json.loads(line)


# --- configuration ------------------------------------------------------------------------------

VALID = {
    "_env_file": None,
    "database_url": "postgresql://u:p@h/db",
    "qdrant_url": "http://q",
    "llm_provider": "fake",
    "registration_mode": "open",
    "jwt_secret": "0123456789abcdef0123456789abcdef",
}


def test_settings_defaults_and_driver():
    settings = load_settings(**VALID)
    assert settings.database_url == "postgresql+asyncpg://u:p@h/db"
    assert settings.unverified_rules_allowed
    assert not load_settings(**VALID, env="production").unverified_rules_allowed


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"llm_provider": "gemini"}, "GEMINI_API_KEY"),
        ({"storage_backend": "s3"}, "S3_BUCKET"),
        ({"registration_mode": "invite"}, "INVITE_CODE"),
        ({"jwt_secret": "short-secret-value"}, "JWT_SECRET"),
        ({"env": "production", "jwt_secret": "change-me-" * 5}, "JWT_SECRET"),
    ],
)
def test_bad_settings_give_a_clear_message(changes, expected, monkeypatch):
    for name in ("GEMINI_API_KEY", "S3_BUCKET", "INVITE_CODE"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ConfigError) as error:
        load_settings(**(VALID | changes))
    assert expected in str(error.value)
    assert str(changes.get("jwt_secret", "\0")) not in str(error.value)


def test_docs_are_hidden_in_production(settings: Settings):
    production = settings.model_copy(update={"env": "production"})
    paths = {getattr(r, "path", "") for r in create_app(production).routes}
    assert "/docs" not in paths
    assert "/openapi.json" not in paths
