import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.citations import SourceRegister
from app.core.config import Settings
from app.db.session import SessionFactory
from app.fiscal.rules_loader import FiscalRules
from app.llm.base import LLMClient
from app.rag.retriever import Retriever
from app.storage import Storage


@dataclass
class ToolContext:
    """What tools may use. Built by the backend for each turn; nothing here comes from the model.

    In particular `user_id` is the authenticated user: tools look objects up through repositories
    scoped to it.
    """

    user_id: uuid.UUID
    conversation_id: uuid.UUID
    message_id: uuid.UUID
    settings: Settings
    session_factory: SessionFactory
    storage: Storage
    llm: LLMClient
    retriever: Retriever
    rules: FiscalRules
    sources: SourceRegister = field(default_factory=SourceRegister)
    attachments: list[dict[str, Any]] = field(default_factory=list)
    """Reports and extractions produced in this turn, shown as cards under the answer."""
    executions: list[dict[str, Any]] = field(default_factory=list)
    """Name, status and durable IDs of each tool call, for the history note."""
    _db: AsyncSession | None = None

    @property
    def db(self) -> AsyncSession:
        """The session of the running tool; the dispatcher opens and commits it."""
        assert self._db is not None, "no tool is running"
        return self._db
