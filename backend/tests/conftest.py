import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.core.config import Settings
from app.db.models import Base
from app.fiscal.rules_loader import FiscalRules, RuleSource, VatRatesRule
from app.fixtures import TEST_CORPUS, make_test_corpus
from app.llm.fake import FakeLLM, FakeTurn
from app.main import create_app
from app.rag.ingest.pipeline import ParsedDocument, index_document, parse_document
from app.services import Services, build_services

PASSWORD = "correct horse battery"


def fake_rule(**changes: Any) -> VatRatesRule:
    """Rates nobody could mistake for real ones."""
    values: dict[str, Any] = {
        "id": "fake_rates",
        "kind": "vat_rates",
        "description": "Taux fictifs",
        "rates_percent": ["50", "12.5"],
        "effective_from": date(2000, 1, 1),
        "effective_to": None,
        "source": RuleSource(document="TEST", edition=1999, article="9001", page=1),
        "verified": True,
        "verified_by": "test",
        "verified_on": date(2000, 1, 1),
    }
    return VatRatesRule.model_validate(values | changes)


@pytest.fixture
def rule() -> VatRatesRule:
    return fake_rule()


@pytest.fixture
def settings(tmp_path: Any) -> Settings:
    # SQLite by default; CI also runs the suite against PostgreSQL through TEST_DATABASE_URL.
    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite+aiosqlite:///{tmp_path}/test.db"
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        env="test",
        database_url=url,
        qdrant_url=":memory:",
        llm_provider="fake",
        embedding_dimensions=256,
        storage_backend="local",
        local_storage_path=str(tmp_path / "storage"),
        jwt_secret="test-secret-test-secret-test-secret",  # type: ignore[arg-type]
        registration_mode="open",
        cors_origins="http://app.test",
        log_level="INFO",
    )


@pytest.fixture
async def services(settings: Settings) -> AsyncIterator[Services]:
    built = build_services(settings)
    built.rules = FiscalRules((fake_rule(),), allow_unverified=True)
    async with built.engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    yield built
    await built.close()


@pytest.fixture(scope="session")
def test_pdf() -> bytes:
    return make_test_corpus()


@pytest.fixture(scope="session")
def parsed(test_pdf: bytes) -> ParsedDocument:
    return asyncio.run(parse_document(test_pdf, TEST_CORPUS, None))


@pytest.fixture
async def corpus(services: Services, test_pdf: bytes, parsed: ParsedDocument) -> Services:
    await index_document(test_pdf, TEST_CORPUS, parsed, services.ingest())
    return services


@pytest.fixture
async def app(services: Services) -> AsyncIterator[FastAPI]:
    application = create_app(services.settings, services)
    async with application.router.lifespan_context(application):
        yield application


@dataclass
class ApiUser:
    client: httpx.AsyncClient
    email: str
    id: str

    async def conversation(self) -> str:
        return (await self.client.post("/conversations", json={})).json()["id"]

    async def upload(self, data: bytes, name: str = "facture.pdf") -> httpx.Response:
        return await self.client.post("/files", files={"file": (name, data)})

    async def send(self, conversation: str, content: str, files: list[str] | None = None) -> "Sse":
        response = await self.client.post(
            f"/conversations/{conversation}/messages",
            json={"content": content, "attachment_ids": files or []},
        )
        return Sse(response.status_code, response.text)

    async def messages(self, conversation: str) -> list[dict[str, Any]]:
        return (await self.client.get(f"/conversations/{conversation}")).json()["messages"]


@dataclass
class Sse:
    status: int
    raw: str
    events: list[tuple[str, dict[str, Any]]] = field(init=False)

    def __post_init__(self) -> None:
        self.events = []
        if self.status != 200:
            return
        for block in self.raw.split("\n\n"):
            lines = dict(ln.split(": ", 1) for ln in block.splitlines() if not ln.startswith(":"))
            if "event" in lines:
                self.events.append((lines["event"], json.loads(lines["data"])))

    def names(self) -> list[str]:
        """Event names, with runs of `delta` collapsed."""
        names: list[str] = []
        for name, _ in self.events:
            if name != "delta" or names[-1:] != ["delta"]:
                names.append(name)
        return names

    def last(self, name: str) -> dict[str, Any]:
        return next(data for n, data in reversed(self.events) if n == name)


@pytest.fixture
async def make_user(app: FastAPI) -> AsyncIterator[Callable[..., Any]]:
    clients: list[httpx.AsyncClient] = []

    async def make(email: str | None = None) -> ApiUser:
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://api.test",
        )
        clients.append(client)
        email = email or f"{uuid.uuid4().hex[:8]}@example.com"
        body = (
            await client.post("/auth/register", json={"email": email, "password": PASSWORD})
        ).json()
        client.headers["Authorization"] = f"Bearer {body['access_token']}"
        return ApiUser(client, email, body["user"]["id"])

    yield make
    for client in clients:
        await client.aclose()


@pytest.fixture
async def alice(make_user: Callable[..., Any]) -> ApiUser:
    return await make_user()


@pytest.fixture
async def bob(make_user: Callable[..., Any]) -> ApiUser:
    return await make_user()


@pytest.fixture
def script(services: Services) -> Callable[..., FakeLLM]:
    """Replace the model by one that plays the given turns."""

    def install(*turns: Any, document: Any = None) -> FakeLLM:
        llm = FakeLLM(
            [FakeTurn(text=t) if isinstance(t, str) else t for t in turns], document=document
        )
        services.llm = llm
        return llm

    return install


def dec(text: str) -> Decimal:
    return Decimal(text)
