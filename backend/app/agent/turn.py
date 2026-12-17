"""One chat turn from the stored user message to the stored answer (§3.1).

The turn runs in its own task and talks to the HTTP response through a queue. That separation
gives the keep-alive comments, the whole-turn timeout, and a clean stop when the client leaves:
closing the response cancels the task, which still stores what it had produced.
"""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any

from app.agent.citations import resolve_citations
from app.agent.context import ToolContext
from app.agent.dispatcher import Dispatcher
from app.agent.events import KEEP_ALIVE, Event
from app.agent.history import MAX_HISTORY_MESSAGES, build_history
from app.agent.loop import LoopState, run_loop
from app.agent.prompts import build_system_prompt, strip_notes, tool_note
from app.core.errors import AppError, not_found
from app.core.text import storable
from app.db.models import File, Message
from app.db.repositories import (
    ConversationRepo,
    CorpusRepo,
    ExtractionRepo,
    FileRepo,
    MessageRepo,
    UserRepo,
)
from app.llm.base import LLMError
from app.services import Services

logger = logging.getLogger(__name__)

KEEP_ALIVE_SECONDS = 15
ERROR_MESSAGES = {
    "llm_rate_limited": "Le service d'IA est saturé. Réessayez dans une minute.",
    "llm_quota_exhausted": "Le quota quotidien du modèle d'IA est épuisé. Réessayez demain, ou "
    "demandez à l'administrateur de changer de modèle ou de formule.",
    "llm_unavailable": "Le service d'IA est momentanément indisponible. Réessayez plus tard.",
    "llm_blocked": "Le service d'IA a refusé de traiter cette demande.",
    "llm_empty_response": "Le modèle n'a pas produit de réponse. Reformulez votre question.",
    "llm_error": "Le service d'IA a renvoyé une erreur. Réessayez.",
    "turn_timeout": "La réponse a pris trop de temps et a été interrompue.",
    "client_disconnected": "La réponse a été interrompue.",
    "internal_error": "Une erreur interne a interrompu la réponse.",
}


class TurnService:
    def __init__(self, services: Services) -> None:
        self.services = services
        self.dispatcher = Dispatcher(services.registry)
        self._tasks: set[asyncio.Task[None]] = set()
        # In memory: sufficient with one replica (§15). None until the turn's task exists.
        self._busy: dict[uuid.UUID, asyncio.Task[None] | None] = {}

    async def start(
        self,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        content: str,
        attachment_ids: Sequence[uuid.UUID],
    ) -> AsyncIterator[str]:
        """Validate and store the message, then return the event stream.

        Raises AppError before anything is streamed, so those errors keep their HTTP status.
        """
        if conversation_id in self._busy:
            raise AppError(409, "turn_in_progress", "Une réponse est déjà en cours.")
        self._busy[conversation_id] = None
        try:
            message_id = await self._store_question(
                user_id, conversation_id, content, attachment_ids
            )
        except BaseException:
            self._busy.pop(conversation_id, None)
            raise
        queue: asyncio.Queue[Event | None] = asyncio.Queue()
        task = asyncio.create_task(self._run(user_id, conversation_id, message_id, queue))
        self._tasks.add(task)
        self._busy[conversation_id] = task

        def finished(done: asyncio.Task[None]) -> None:
            self._tasks.discard(done)
            self._busy.pop(conversation_id, None)

        task.add_done_callback(finished)
        return self._stream(queue, task)

    async def stop(self, conversation_id: uuid.UUID) -> None:
        """Stop the answer being written in this conversation, and wait until it is stored."""
        task = self._busy.get(conversation_id)
        if task is not None:
            task.cancel()
            await asyncio.wait({task}, timeout=10)

    async def shutdown(self) -> None:
        for task in self._tasks:
            task.cancel()
        with suppress(TimeoutError):
            await asyncio.wait_for(asyncio.gather(*self._tasks, return_exceptions=True), 10)

    async def _stream(
        self, queue: asyncio.Queue[Event | None], task: asyncio.Task[None]
    ) -> AsyncIterator[str]:
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), KEEP_ALIVE_SECONDS)
                except TimeoutError:
                    yield KEEP_ALIVE
                    continue
                if event is None:
                    return
                yield event.encode()
        finally:
            task.cancel()  # no effect on a finished turn

    async def _store_question(
        self,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        content: str,
        attachment_ids: Sequence[uuid.UUID],
    ) -> uuid.UUID:
        async with self.services.session_factory() as db:
            conversation = await ConversationRepo(db, user_id).get(conversation_id)
            if conversation is None:
                raise not_found("Conversation")
            files = await FileRepo(db, user_id).get_many(attachment_ids)
            if len(files) != len(set(attachment_ids)) or any(f.kind != "upload" for f in files):
                raise not_found("Fichier joint")
            limit = self.services.settings.daily_message_limit
            if not await UserRepo(db).consume_daily_message(user_id, limit):
                raise AppError(
                    429,
                    "daily_limit_reached",
                    f"Vous avez atteint la limite de {limit} messages par jour. "
                    "Elle est remise à zéro à minuit (UTC).",
                )
            now = datetime.now(UTC)
            db.add(
                Message(
                    conversation_id=conversation_id,
                    role="user",
                    content=content,
                    attachments=[_upload(f) for f in files],
                    created_at=now,
                )
            )
            # The answer exists from the start, as "stopped": a crash leaves a truthful record.
            answer = Message(
                conversation_id=conversation_id,
                role="assistant",
                status="stopped",
                model=self.services.llm.model,
                created_at=now + timedelta(milliseconds=1),
            )
            db.add(answer)
            conversation.updated_at = now
            if not conversation.title:
                conversation.title = " ".join(content.split())[:80]
            await db.commit()
            return answer.id

    async def _run(
        self,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        message_id: uuid.UUID,
        queue: asyncio.Queue[Event | None],
    ) -> None:
        try:
            await self._turn(user_id, conversation_id, message_id, queue)
        finally:
            # Whatever happened, the response must end.
            queue.put_nowait(None)

    async def _turn(
        self,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        message_id: uuid.UUID,
        queue: asyncio.Queue[Event | None],
    ) -> None:
        s = self.services
        state = LoopState()
        ctx = ToolContext(
            user_id=user_id,
            conversation_id=conversation_id,
            message_id=message_id,
            settings=s.settings,
            session_factory=s.session_factory,
            storage=s.storage,
            llm=s.llm,
            retriever=s.retriever,
            rules=s.rules,
        )
        status, code = "complete", None
        await queue.put(Event("message_start", {"message_id": str(message_id)}))
        try:
            async with asyncio.timeout(s.settings.turn_timeout_seconds):
                async with s.session_factory() as db:
                    documents = await CorpusRepo(db).all()
                    # One more than the cap: the placeholder of this answer is among them.
                    recent = await MessageRepo(db, user_id).recent(
                        conversation_id, MAX_HISTORY_MESSAGES + 1
                    )
                contents = build_history([m for m in recent if m.id != message_id])
                system = build_system_prompt(documents, datetime.now(UTC).date())
                await run_loop(
                    s.llm, system, contents, self.dispatcher, ctx, queue.put,
                    s.settings.max_tool_iterations, state,
                )  # fmt: skip
            if state.limit_reached:
                status, code = "error", "tool_limit_reached"
        except asyncio.CancelledError:
            status, code = "stopped", "client_disconnected"
        except TimeoutError:
            status, code = "error", "turn_timeout"
        except LLMError as exc:
            status, code = "error", exc.code
        except Exception:
            logger.exception("turn_failed", extra={"message_id": str(message_id)})
            status, code = "error", "internal_error"

        # Not cancelled again from here on: the response that would do it is already closed.
        try:
            final = await self._store_answer(ctx, state, status, code)
        except Exception:
            logger.exception("answer_not_stored", extra={"message_id": str(message_id)})
            final, code = None, "internal_error"
        if code or final is None:
            message = state.text if state.limit_reached else ERROR_MESSAGES.get(
                code or "", ERROR_MESSAGES["internal_error"]
            )  # fmt: skip
            await queue.put(
                Event("error", {"code": code, "message": message, "message_id": str(message_id)})
            )
        else:
            await queue.put(Event("message_end", final))

    async def _store_answer(
        self, ctx: ToolContext, state: LoopState, status: str, code: str | None
    ) -> dict[str, Any]:
        # What is sent to the interface is what is stored.
        cited = resolve_citations(storable(strip_notes(state.text)), ctx.sources)
        usage = {
            "input_tokens": state.usage.input_tokens,
            "output_tokens": state.usage.output_tokens,
        }
        async with self.services.session_factory() as db:
            await MessageRepo(db, ctx.user_id).finish(
                ctx.message_id,
                content=cited.text,
                citations=cited.citations,
                attachments=ctx.attachments,
                tool_note=tool_note(ctx.executions),
                status=status,
                **usage,
            )
            await db.commit()
            attachments = await hydrate_attachments(
                ExtractionRepo(db, ctx.user_id), ctx.attachments
            )
        logger.info(
            "turn",
            extra={
                "message_id": str(ctx.message_id),
                "status": status,
                "error_code": code,
                "tools": [e["tool"] for e in ctx.executions],
                "citations": len(cited.citations),
                "invalid_markers": len(cited.invalid_markers),
                **usage,
            },
        )
        return {
            "message_id": str(ctx.message_id),
            # The authoritative text: invalid markers removed, remarks before tool calls dropped.
            "content": cited.text,
            "citations": cited.citations,
            "attachments": attachments,
            "usage": usage,
        }


def _upload(file: File) -> dict[str, Any]:
    return {
        "kind": "upload",
        "file_id": str(file.id),
        "filename": file.filename,
        "mime_type": file.mime_type,
    }


async def hydrate_attachments(
    repo: ExtractionRepo, attachments: Sequence[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Messages store only the ID of an extraction, so that deleting the file really deletes the
    invoice data. The data is added back for display while it exists."""
    ids = [uuid.UUID(a["extraction_id"]) for a in attachments if a["kind"] == "extraction"]
    found = await repo.get_many(ids) if ids else {}
    result = []
    for attachment in attachments:
        if attachment["kind"] == "extraction":
            extraction = found.get(uuid.UUID(attachment["extraction_id"]))
            attachment = {
                **attachment,
                "data": extraction.data if extraction else None,
                "issues": extraction.issues if extraction else [],
            }
        result.append(attachment)
    return result
