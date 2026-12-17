"""The LLM interface. Content is exchanged as `google.genai` types in both implementations, so
that what Gemini returns (thought signatures included) is sent back unmodified."""

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from google.genai import types
from pydantic import BaseModel


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def add(self, other: "Usage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens


@dataclass
class LLMResponse:
    """The complete response of one model call."""

    content: types.Content
    function_calls: list[types.FunctionCall] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    truncated: bool = False


@dataclass
class LLMChunk:
    """A piece of streamed text, or (last chunk only) the complete response."""

    text: str = ""
    response: LLMResponse | None = None


class LLMError(Exception):
    """A model call failed. `code` is safe to show; provider details are not carried."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class LLMClient(Protocol):
    model: str

    def stream(
        self,
        *,
        system: str,
        contents: Sequence[types.Content],
        tools: Sequence[types.FunctionDeclaration],
    ) -> AsyncIterator[LLMChunk]: ...

    async def read_document[T: BaseModel](
        self, *, instruction: str, data: bytes, mime_type: str, schema: type[T]
    ) -> T:
        """Multimodal call with structured output (invoice extraction, page transcription)."""
        ...


def text_content(role: str, *texts: str) -> types.Content:
    return types.Content(role=role, parts=[types.Part(text=t) for t in texts])


def function_response(call: types.FunctionCall, result: dict[str, Any]) -> types.Part:
    return types.Part(
        function_response=types.FunctionResponse(id=call.id, name=call.name, response=result)
    )
