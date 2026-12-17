"""Runs one tool call. Never raises into the loop: every failure becomes a structured result."""

import asyncio
import logging
import time
from dataclasses import replace
from typing import Any

from google.genai import types
from pydantic import ValidationError

from app.agent.context import ToolContext
from app.agent.registry import ToolError, ToolRegistry, ToolResult
from app.db.models import ToolExecution

logger = logging.getLogger(__name__)


def error_result(code: str, message: str, **details: Any) -> ToolResult:
    return {"error": {"code": code, "message": message, **details}}


class Dispatcher:
    def __init__(self, registry: ToolRegistry) -> None:
        self.registry = registry

    async def execute(self, call: types.FunctionCall, ctx: ToolContext) -> ToolResult:
        name = call.name or ""
        started = time.perf_counter()
        result = await self._run(name, call.args or {}, ctx)
        duration = round((time.perf_counter() - started) * 1000)
        error = result.get("error")
        code = error["code"] if error else None
        ctx.executions.append(
            {
                "tool": name,
                "status": "error" if error else "ok",
                "error_code": code,
                "ids": {k: result[k] for k in ("extraction_id", "file_id") if k in result},
            }
        )
        logger.info("tool", extra={"tool": name, "error_code": code, "duration_ms": duration})
        await self._record(name, call.args or {}, code, duration, ctx)
        return result

    async def _run(self, name: str, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        tool = self.registry.get(name)
        if tool is None:
            available = ", ".join(self.registry.names())
            return error_result("unknown_tool", f"Outil inconnu. Outils disponibles : {available}.")
        try:
            parsed = tool.args_model.model_validate(args)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in exc.errors()
            )
            return error_result("invalid_arguments", problems)
        try:
            async with asyncio.timeout(tool.timeout), ctx.session_factory() as db:
                # The copy shares the register and lists; only the session is its own.
                result = await tool.run(parsed, replace(ctx, _db=db))
                await db.commit()
                return result
        except ToolError as exc:
            return error_result(exc.code, exc.message, **exc.details)
        except TimeoutError:
            return error_result("tool_timeout", "L'outil n'a pas répondu dans le délai prévu.")
        except Exception:
            logger.exception("tool_failed", extra={"tool": name})
            return error_result("tool_failed", "L'outil a rencontré une erreur interne.")

    async def _record(
        self, name: str, args: dict[str, Any], code: str | None, duration: int, ctx: ToolContext
    ) -> None:
        try:
            async with ctx.session_factory() as db:
                db.add(
                    ToolExecution(
                        message_id=ctx.message_id,
                        user_id=ctx.user_id,
                        seq=len(ctx.executions),
                        tool_name=name[:100],
                        arguments=args,
                        status="error" if code else "ok",
                        error_code=code,
                        duration_ms=duration,
                    )
                )
                await db.commit()
        except Exception:
            logger.exception("tool_execution_not_recorded", extra={"tool": name})
