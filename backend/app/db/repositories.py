"""All database access. Every query on user-owned data takes `user_id` and filters on it;
a row that belongs to someone else is indistinguishable from a row that does not exist."""

import uuid
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Conversation,
    CorpusDocument,
    DailyUsage,
    Extraction,
    Feedback,
    File,
    Message,
    ToolExecution,
    User,
)


class UserRepo:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get(self, user_id: uuid.UUID) -> User | None:
        return await self.db.get(User, user_id)

    async def by_email(self, email: str) -> User | None:
        return await self.db.scalar(select(User).where(User.email == normalize_email(email)))

    async def create(self, email: str, password_hash: str, role: str = "user") -> User:
        user = User(email=normalize_email(email), password_hash=password_hash, role=role)
        self.db.add(user)
        await self.db.flush()
        return user

    async def consume_daily_message(self, user_id: uuid.UUID, limit: int) -> bool:
        """Count one message for today. False when the limit is already reached."""
        # The row lock serialises concurrent requests of the same user.
        await self.db.execute(select(User.id).where(User.id == user_id).with_for_update())
        today = datetime.now(UTC).date()
        usage = await self.db.get(DailyUsage, (user_id, today))
        if usage is None:
            usage = DailyUsage(user_id=user_id, day=today, message_count=0)
            self.db.add(usage)
        if usage.message_count >= limit:
            return False
        usage.message_count += 1
        await self.db.flush()
        return True


def normalize_email(email: str) -> str:
    return email.strip().lower()


class ConversationRepo:
    def __init__(self, db: AsyncSession, user_id: uuid.UUID) -> None:
        self.db = db
        self.user_id = user_id

    async def all(self) -> Sequence[Conversation]:
        query = (
            select(Conversation)
            .where(Conversation.user_id == self.user_id)
            .order_by(Conversation.updated_at.desc())
            .limit(200)
        )
        return (await self.db.scalars(query)).all()

    async def get(self, conversation_id: uuid.UUID) -> Conversation | None:
        return await self.db.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.user_id == self.user_id
            )
        )

    async def create(self, title: str = "") -> Conversation:
        conversation = Conversation(user_id=self.user_id, title=title)
        self.db.add(conversation)
        await self.db.flush()
        return conversation

    async def files_only_here(self, conversation_id: uuid.UUID) -> list[File]:
        """The uploads and reports that appear in this conversation and in no other one."""
        rows = await self.db.execute(
            select(Message.conversation_id, Message.attachments)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.user_id == self.user_id, Message.attachments != [])
        )
        here: set[uuid.UUID] = set()
        elsewhere: set[uuid.UUID] = set()
        for owner, attachments in rows:
            ids = {uuid.UUID(a["file_id"]) for a in attachments or [] if a.get("file_id")}
            (here if owner == conversation_id else elsewhere).update(ids)
        return await FileRepo(self.db, self.user_id).get_many(sorted(here - elsewhere))

    async def delete(self, conversation_id: uuid.UUID) -> bool:
        result = await self.db.execute(
            delete(Conversation)
            .where(Conversation.id == conversation_id, Conversation.user_id == self.user_id)
            .returning(Conversation.id)
        )
        return result.first() is not None


class MessageRepo:
    def __init__(self, db: AsyncSession, user_id: uuid.UUID) -> None:
        self.db = db
        self.user_id = user_id

    def _owned(self) -> Any:
        return (
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.user_id == self.user_id)
        )

    async def all(self, conversation_id: uuid.UUID) -> Sequence[Message]:
        query = (
            self._owned()
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at)
        )
        return (await self.db.scalars(query)).all()

    async def recent(self, conversation_id: uuid.UUID, limit: int) -> Sequence[Message]:
        query = (
            self._owned()
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.desc())
            .limit(limit)
        )
        return list(reversed((await self.db.scalars(query)).all()))

    async def get(self, message_id: uuid.UUID) -> Message | None:
        return await self.db.scalar(self._owned().where(Message.id == message_id))

    async def finish(self, message_id: uuid.UUID, **values: Any) -> None:
        owned = select(Conversation.id).where(Conversation.user_id == self.user_id)
        await self.db.execute(
            update(Message)
            .where(Message.id == message_id, Message.conversation_id.in_(owned))
            .values(**values)
        )

    async def tools_used(self, message_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
        rows = await self.db.execute(
            select(ToolExecution.message_id, ToolExecution.tool_name)
            .where(
                ToolExecution.message_id.in_(list(message_ids)),
                ToolExecution.user_id == self.user_id,
            )
            .order_by(ToolExecution.seq)
        )
        used: dict[uuid.UUID, list[str]] = {}
        for message_id, name in rows:
            used.setdefault(message_id, []).append(name)
        return used

    async def feedback(self, message_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Feedback]:
        rows = await self.db.scalars(
            select(Feedback).where(
                Feedback.message_id.in_(list(message_ids)), Feedback.user_id == self.user_id
            )
        )
        return {f.message_id: f for f in rows}

    async def set_feedback(self, message_id: uuid.UUID, rating: str, comment: str | None) -> None:
        existing = await self.db.scalar(
            select(Feedback).where(
                Feedback.message_id == message_id, Feedback.user_id == self.user_id
            )
        )
        if existing:
            existing.rating, existing.comment = rating, comment
        else:
            self.db.add(
                Feedback(
                    message_id=message_id, user_id=self.user_id, rating=rating, comment=comment
                )
            )
        await self.db.flush()


class FileRepo:
    def __init__(self, db: AsyncSession, user_id: uuid.UUID) -> None:
        self.db = db
        self.user_id = user_id

    async def get(self, file_id: uuid.UUID) -> File | None:
        return await self.db.scalar(
            select(File).where(File.id == file_id, File.user_id == self.user_id)
        )

    async def get_many(self, file_ids: Sequence[uuid.UUID]) -> list[File]:
        rows = await self.db.scalars(
            select(File).where(File.id.in_(file_ids), File.user_id == self.user_id)
        )
        by_id = {f.id: f for f in rows}
        # In the order asked, each file once.
        return [by_id[i] for i in dict.fromkeys(file_ids) if i in by_id]

    async def stored_bytes(self) -> int:
        total = await self.db.scalar(
            select(func.coalesce(func.sum(File.size_bytes), 0)).where(File.user_id == self.user_id)
        )
        return int(total or 0)

    async def create(self, **values: Any) -> File:
        file = File(user_id=self.user_id, **values)
        self.db.add(file)
        await self.db.flush()
        return file

    async def delete(self, file: File) -> None:
        await self.db.execute(delete(File).where(File.id == file.id, File.user_id == self.user_id))


class ExtractionRepo:
    def __init__(self, db: AsyncSession, user_id: uuid.UUID) -> None:
        self.db = db
        self.user_id = user_id

    async def get_many(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Extraction]:
        rows = await self.db.scalars(
            select(Extraction).where(Extraction.id.in_(ids), Extraction.user_id == self.user_id)
        )
        return {e.id: e for e in rows}

    async def get(self, extraction_id: uuid.UUID) -> Extraction | None:
        return (await self.get_many([extraction_id])).get(extraction_id)

    async def create(
        self, file_id: uuid.UUID, data: dict[str, Any], issues: list[dict[str, Any]]
    ) -> Extraction:
        extraction = Extraction(file_id=file_id, user_id=self.user_id, data=data, issues=issues)
        self.db.add(extraction)
        await self.db.flush()
        return extraction


class CorpusRepo:
    """Shared reference data: not scoped by user."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def all(self) -> Sequence[CorpusDocument]:
        query = select(CorpusDocument).order_by(
            CorpusDocument.edition_year.desc(), CorpusDocument.id
        )
        return (await self.db.scalars(query)).all()

    async def upsert(self, **values: Any) -> None:
        await self.db.merge(CorpusDocument(**values))
        await self.db.flush()

    async def count(self) -> int:
        return await self.db.scalar(select(func.count()).select_from(CorpusDocument)) or 0
