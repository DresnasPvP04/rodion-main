"""Gemini through the google-genai SDK (`generate_content`, see docs/DECISIONS.md)."""

import asyncio
import logging
import random
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence

import httpx
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, ValidationError

from app.llm.base import LLMChunk, LLMError, LLMResponse, Usage

logger = logging.getLogger(__name__)

MAX_RETRIES = 3
# A per-minute quota frees up within the minute; a longer wait means a daily quota is used up.
MAX_REQUESTED_WAIT = 65
RETRY_STATUS = {429, 500, 502, 503, 504}
_BLOCKED = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "MODEL_ARMOR"}


def is_retryable(exc: Exception) -> bool:
    if isinstance(exc, errors.APIError):
        return exc.code in RETRY_STATUS
    return isinstance(exc, httpx.TransportError)


def to_llm_error(exc: Exception) -> LLMError:
    if isinstance(exc, errors.APIError):
        logger.warning("llm_error", extra={"status": exc.code})
        if exc.code == 429:
            # A wait too long to sit through means a daily quota, not a busy minute.
            daily = (requested_delay(exc) or 0) > MAX_REQUESTED_WAIT
            return LLMError("llm_quota_exhausted" if daily else "llm_rate_limited")
        return LLMError("llm_unavailable" if exc.code in RETRY_STATUS else "llm_error")
    logger.warning("llm_error", extra={"error_type": type(exc).__name__})
    return LLMError("llm_unavailable")


def requested_delay(exc: Exception) -> float | None:
    """The wait the API asks for when a quota is exceeded (`"retryDelay": "12s"`)."""
    if not isinstance(exc, errors.APIError) or not isinstance(exc.details, dict):
        return None
    for detail in exc.details.get("error", {}).get("details") or []:
        match = re.fullmatch(r"([\d.]+)s", str(detail.get("retryDelay", "")))
        if match:
            return float(match[1])
    return None


def retry_wait(exc: Exception, attempt: int) -> float | None:
    """Seconds to wait before another attempt, or None when another attempt is pointless."""
    if attempt == MAX_RETRIES or not is_retryable(exc):
        return None
    asked = requested_delay(exc)
    if asked is None:
        return 2**attempt + random.random()
    return asked + 1 if asked <= MAX_REQUESTED_WAIT else None


async def backoff(seconds: float) -> None:
    if seconds > 5:
        logger.info("llm_waiting", extra={"seconds": round(seconds)})
    await asyncio.sleep(seconds)


async def with_retries[T](call: Callable[[], Awaitable[T]]) -> T:
    """Run a Gemini call, retrying rate limits and server errors with exponential backoff."""
    for attempt in range(MAX_RETRIES + 1):
        try:
            return await call()
        except (errors.APIError, httpx.TransportError) as exc:
            wait = retry_wait(exc, attempt)
            if wait is None:
                raise to_llm_error(exc) from exc
            await backoff(wait)
    raise AssertionError("unreachable")


class GeminiClient:
    def __init__(self, api_key: str, model: str) -> None:
        self.model = model
        self.client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=120_000))

    async def stream(
        self,
        *,
        system: str,
        contents: Sequence[types.Content],
        tools: Sequence[types.FunctionDeclaration],
    ) -> AsyncIterator[LLMChunk]:
        config = types.GenerateContentConfig(
            system_instruction=system,
            tools=[types.Tool(function_declarations=list(tools))] if tools else None,
            # The backend runs the tool loop itself (§5.1).
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        parts: list[types.Part] = []
        usage = Usage()
        finish: str | None = None
        for attempt in range(MAX_RETRIES + 1):
            try:
                stream = await self.client.aio.models.generate_content_stream(
                    model=self.model, contents=list(contents), config=config
                )
                async for chunk in stream:
                    if meta := chunk.usage_metadata:
                        usage = Usage(
                            (meta.prompt_token_count or 0)
                            + (meta.tool_use_prompt_token_count or 0),
                            (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0),
                        )
                    if not chunk.candidates:
                        if chunk.prompt_feedback and chunk.prompt_feedback.block_reason:
                            raise LLMError("llm_blocked")
                        continue
                    candidate = chunk.candidates[0]
                    if candidate.finish_reason:
                        finish = candidate.finish_reason.value
                    for part in (candidate.content.parts if candidate.content else None) or []:
                        # Kept exactly as received: signatures must go back untouched.
                        parts.append(part)
                        if part.text and not part.thought:
                            yield LLMChunk(text=part.text)
                break
            except (errors.APIError, httpx.TransportError) as exc:
                # Once output has reached the user, a retry would repeat it.
                wait = None if parts else retry_wait(exc, attempt)
                if wait is None:
                    raise to_llm_error(exc) from exc
                await backoff(wait)

        calls = [p.function_call for p in parts if p.function_call]
        if finish in _BLOCKED:
            raise LLMError("llm_blocked")
        if finish not in (None, "STOP", "MAX_TOKENS") and not calls:
            logger.warning("llm_bad_finish", extra={"finish_reason": finish})
            raise LLMError("llm_error")
        yield LLMChunk(
            response=LLMResponse(
                content=types.Content(role="model", parts=parts),
                function_calls=calls,
                usage=usage,
                truncated=finish == "MAX_TOKENS",
            )
        )

    async def read_document[T: BaseModel](
        self, *, instruction: str, data: bytes, mime_type: str, schema: type[T]
    ) -> T:
        async def call() -> types.GenerateContentResponse:
            return await self.client.aio.models.generate_content(
                model=self.model,
                contents=[
                    types.Content(
                        role="user",
                        parts=[
                            types.Part.from_bytes(data=data, mime_type=mime_type),
                            types.Part(text=instruction),
                        ],
                    )
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=schema,
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                ),
            )

        response = await with_retries(call)
        try:
            return schema.model_validate_json(response.text or "")
        except ValidationError as exc:
            logger.warning("llm_invalid_structured_output", extra={"errors": exc.error_count()})
            raise LLMError("llm_invalid_output") from None
