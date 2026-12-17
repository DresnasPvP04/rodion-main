"""Shared pieces of the evaluation: datasets, services, and one question through the real app."""

import json
import re
import tempfile
import uuid
import warnings
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from sqlalchemy import delete, select

from app.agent.turn import TurnService
from app.core.config import Settings
from app.db.models import Base, File, Message, ToolExecution, User
from app.db.repositories import ConversationRepo, FileRepo, UserRepo
from app.fixtures import TEST_CORPUS, make_test_corpus
from app.rag.ingest.pipeline import index_document, parse_document
from app.services import Services, build_services

warnings.filterwarnings("ignore", message="Payload indexes have no effect")
DATASETS = Path(__file__).parent / "datasets"
KNOWLEDGE_TOOLS = {"search_fiscal_law", "get_article"}


class Row(BaseModel):
    id: str
    question: str
    language: str
    edition_year: int
    expected_articles: list[str] = []
    expected_tool: str | None = None
    must_abstain: bool = False
    answer_points: list[str] = []
    verified: bool = False
    verified_by: str | None = None


def load_rows(path: Path) -> list[Row]:
    lines = path.read_text(encoding="utf-8").splitlines()
    rows = [Row.model_validate_json(line) for line in lines if line.strip()]
    if len({r.id for r in rows}) != len(rows):
        raise ValueError(f"duplicate ids in {path}")
    for row in rows:
        if row.verified and not row.verified_by:
            raise ValueError(f"{row.id}: a verified row needs verified_by")
    return rows


@asynccontextmanager
async def fixture_services(settings: Settings, pdf: bytes | None = None) -> AsyncIterator[Services]:
    """The configured model with a throwaway database and the fictitious corpus."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        isolated = settings.model_copy(
            update={
                "database_url": f"sqlite+aiosqlite:///{folder}/eval.db",
                "qdrant_url": ":memory:",
                "storage_backend": "local",
                "local_storage_path": f"{folder}/storage",
            }
        )
        services = build_services(isolated)
        try:
            async with services.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            pdf = pdf or make_test_corpus()
            parsed = await parse_document(pdf, TEST_CORPUS, None)
            await index_document(pdf, TEST_CORPUS, parsed, services.ingest())
            yield services
        finally:
            await services.close()


@dataclass
class Outcome:
    answer: str = ""
    status: str = ""
    error: str | None = None
    citations: list[dict[str, Any]] = field(default_factory=list)
    attachments: list[dict[str, Any]] = field(default_factory=list)
    tools: list[dict[str, Any]] = field(default_factory=list)
    shown_markers: list[str] = field(default_factory=list)
    """Markers in the text as streamed, before invalid ones are removed."""

    def tool_names(self) -> list[str]:
        return [t["tool"] for t in self.tools]

    @property
    def cited_articles(self) -> set[str]:
        return {c["article_number"] for c in self.citations if c.get("article_number")}


class Session:
    """A temporary user who asks questions. Everything it created is deleted at the end."""

    def __init__(self, services: Services) -> None:
        self.services = services
        services.settings.daily_message_limit = 1_000_000
        self.turns = TurnService(services)
        self.user_id = uuid.UUID(int=0)
        self.last_turn = (uuid.UUID(int=0), uuid.UUID(int=0))
        """Conversation and message of the last question."""

    async def __aenter__(self) -> "Session":
        async with self.services.session_factory() as db:
            email = f"eval-{uuid.uuid4().hex}@eval.invalid"
            user = await UserRepo(db).create(email, "!no-login")
            await db.commit()
            self.user_id = user.id
        return self

    async def __aexit__(self, *_: object) -> None:
        async with self.services.session_factory() as db:
            for key in await db.scalars(
                select(File.storage_key).where(File.user_id == self.user_id)
            ):
                await self.services.storage.delete(key)
            await db.execute(delete(User).where(User.id == self.user_id))
            await db.commit()

    async def add_file(self, data: bytes, filename: str, mime_type: str) -> uuid.UUID:
        key = f"users/{self.user_id}/uploads/{uuid.uuid4()}"
        await self.services.storage.put(key, data, mime_type)
        async with self.services.session_factory() as db:
            file = await FileRepo(db, self.user_id).create(
                kind="upload",
                filename=filename,
                mime_type=mime_type,
                size_bytes=len(data),
                sha256="0" * 64,
                storage_key=key,
            )
            await db.commit()
            return file.id

    async def ask(self, question: str, files: list[uuid.UUID] | None = None) -> Outcome:
        async with self.services.session_factory() as db:
            conversation = await ConversationRepo(db, self.user_id).create("")
            await db.commit()
        outcome = Outcome()
        streamed = ""
        stream = await self.turns.start(self.user_id, conversation.id, question, files or [])
        async for block in stream:
            name, _, data = block.partition("\n")
            if not name.startswith("event: "):
                continue
            payload = json.loads(data.removeprefix("data: "))
            match name.removeprefix("event: "):
                case "delta":
                    streamed += payload["text"]
                case "error":
                    outcome.error = payload["code"]
                case "message_end":
                    outcome.attachments = payload["attachments"]
        outcome.shown_markers = re.findall(r"\bS\d+\b(?=[^\[]*\])", streamed)
        async with self.services.session_factory() as db:
            message = await db.scalar(
                select(Message).where(
                    Message.conversation_id == conversation.id, Message.role == "assistant"
                )
            )
            assert message
            self.last_turn = (conversation.id, message.id)
            executions = await db.scalars(
                select(ToolExecution)
                .where(ToolExecution.message_id == message.id)
                .order_by(ToolExecution.seq)
            )
            outcome.tools = [
                {"tool": e.tool_name, "arguments": e.arguments, "status": e.status,
                 "error_code": e.error_code}
                for e in executions
            ]  # fmt: skip
            outcome.answer, outcome.status = message.content, message.status
            outcome.citations = message.citations
        return outcome
