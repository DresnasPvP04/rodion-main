import asyncio
import sys
from collections.abc import Awaitable, Callable

from app.core.config import ConfigError, get_settings
from app.core.logging import configure_logging
from app.llm.base import LLMError
from app.rag.index import IndexUnavailable
from app.services import Services, build_services


def argument_text(value: str) -> str:
    """An argument as the person typed it, when the terminal damaged its accents on the way.

    GNU make on Windows hands the UTF-8 bytes of a Makefile to the command as if they were the
    ANSI code page: "Général" arrives as "GÃ©nÃ©ral", and that is what was stored and shown.
    Text that survives the journey back (code page → UTF-8) can only be such damage: "Général"
    itself does not, since a lone "é" is not valid UTF-8."""
    raw = value.encode("utf-8", "surrogateescape")
    try:
        value = raw.decode("utf-8")
    except UnicodeDecodeError:
        value = raw.decode("cp1252", "replace")  # the bytes of the code page, passed as they were
    for codec in ("cp1252", "latin-1"):
        try:
            return value.encode(codec).decode("utf-8")
        except UnicodeError:
            continue
    return value


def run_cli(main: Callable[[Services], Awaitable[int]]) -> None:
    """Run an admin command with the configured services. Errors end in one readable line."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]

    async def wrapped() -> int:
        services = build_services(get_settings())
        try:
            return await main(services)
        finally:
            await services.close()

    try:
        configure_logging("WARNING")
        sys.exit(asyncio.run(wrapped()))
    except (ConfigError, ValueError, RuntimeError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)
    except LLMError as exc:
        print(f"error: the model service refused or failed ({exc.code})", file=sys.stderr)
        sys.exit(1)
    except IndexUnavailable as exc:
        reason = getattr(exc, "status_code", None) or type(exc).__name__
        print(f"error: Qdrant did not answer the request ({reason})", file=sys.stderr)
        sys.exit(1)
