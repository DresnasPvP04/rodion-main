"""The bounded tool loop (§5.1)."""

from dataclasses import dataclass, field

from google.genai import types

from app.agent.context import ToolContext
from app.agent.dispatcher import Dispatcher
from app.agent.events import Emit, Event
from app.llm.base import LLMClient, LLMError, LLMResponse, Usage, function_response

LIMIT_MESSAGE = (
    "Je n'ai pas pu terminer cette demande dans le nombre d'étapes autorisé. "
    "Essayez de la découper en questions plus précises."
)
TRUNCATED_NOTE = "\n\n*(Réponse interrompue : longueur maximale atteinte.)*"


@dataclass
class LoopState:
    """Updated as the turn advances, so that a stopped turn can store what was produced."""

    text: str = ""
    usage: Usage = field(default_factory=Usage)
    limit_reached: bool = False


async def run_loop(
    llm: LLMClient,
    system: str,
    contents: list[types.Content],
    dispatcher: Dispatcher,
    ctx: ToolContext,
    emit: Emit,
    max_iterations: int,
    state: LoopState,
) -> None:
    declarations = dispatcher.registry.declarations()
    for _ in range(max_iterations):
        # Text that precedes a tool call is a remark, not the answer: it is not kept.
        state.text = ""
        response: LLMResponse | None = None
        async for chunk in llm.stream(system=system, contents=contents, tools=declarations):
            if chunk.text:
                state.text += chunk.text
                await emit(Event("delta", {"text": chunk.text}))
            if chunk.response:
                response = chunk.response
        if response is None:
            raise LLMError("llm_error")
        state.usage.add(response.usage)
        contents.append(response.content)  # unmodified: it carries the thought signatures

        if not response.function_calls:
            if not state.text.strip():
                raise LLMError("llm_empty_response")
            if response.truncated:
                state.text += TRUNCATED_NOTE
            return

        parts: list[types.Part] = []
        for call in response.function_calls:
            name = call.name or ""
            tool = dispatcher.registry.get(name)
            await emit(
                Event("tool_start", {"tool": name, "label": tool.label if tool else "Outil…"})
            )
            known_sources = len(ctx.sources)
            result = await dispatcher.execute(call, ctx)
            status = "error" if "error" in result else "ok"
            await emit(Event("tool_end", {"tool": name, "status": status}))
            if len(ctx.sources) > known_sources:
                await emit(Event("sources", {"sources": ctx.sources.sources()}))
            parts.append(function_response(call, result))
        contents.append(types.Content(role="user", parts=parts))
    state.text = LIMIT_MESSAGE
    state.limit_reached = True
