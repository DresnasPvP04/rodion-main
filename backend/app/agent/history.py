"""Model input rebuilt from stored messages (§5.4)."""

from collections.abc import Sequence

from google.genai import types

from app.agent.citations import describe_markers
from app.agent.prompts import attachments_note
from app.db.models import Message
from app.llm.base import text_content

MAX_HISTORY_MESSAGES = 20
MAX_HISTORY_TOKENS = 12_000


def message_parts(message: Message) -> list[str]:
    if message.role == "user":
        uploads = [a for a in message.attachments if a["kind"] == "upload"]
        return [message.content, *([attachments_note(uploads)] if uploads else [])]
    parts = [describe_markers(message.content, message.citations)] if message.content else []
    if message.tool_note:
        parts.append(f"<note_systeme>{message.tool_note}</note_systeme>")
    return parts


def build_history(messages: Sequence[Message]) -> list[types.Content]:
    """The most recent messages within both limits, oldest first, starting with a user message."""
    kept: list[tuple[str, list[str]]] = []
    budget = MAX_HISTORY_TOKENS
    for message in reversed(messages[-MAX_HISTORY_MESSAGES:]):
        parts = message_parts(message)
        if not parts:
            continue
        budget -= sum(len(p) for p in parts) // 4
        if budget < 0:
            break
        kept.append(("user" if message.role == "user" else "model", parts))
    kept.reverse()
    while kept and kept[0][0] != "user":
        kept.pop(0)
    return [text_content(role, *parts) for role, parts in kept]
