import asyncio
import logging
from collections.abc import Awaitable

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.deps import ServicesDep

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(services: ServicesDep) -> JSONResponse:
    async def database() -> None:
        async with services.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    async def check(name: str, probe: Awaitable[None]) -> tuple[str, str]:
        try:
            await asyncio.wait_for(probe, 5)
        except Exception as exc:
            logger.warning("not_ready", extra={"check": name, "error_type": type(exc).__name__})
            return name, "down"
        return name, "up"

    checks = dict(
        await asyncio.gather(
            check("postgresql", database()), check("qdrant", services.index.ping())
        )
    )
    up = all(state == "up" for state in checks.values())
    return JSONResponse(
        {"status": "ready" if up else "unavailable", "checks": checks}, 200 if up else 503
    )
