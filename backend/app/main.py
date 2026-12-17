"""Application factory. Run with `uvicorn app.main:create_app --factory`."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.agent.turn import TurnService
from app.api import auth, conversations, feedback, files, health, sources
from app.core.config import Settings, get_settings
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import BodySizeLimitMiddleware, RequestContextMiddleware
from app.services import Services, build_services

MAX_BODY_BYTES = files.MAX_BYTES + 64 * 1024  # room for the multipart envelope


def create_app(settings: Settings | None = None, services: Services | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.services = services or build_services(settings)
        app.state.turns = TurnService(app.state.services)
        yield
        await app.state.turns.shutdown()
        if services is None:
            await app.state.services.close()

    docs = settings.env != "production"
    app = FastAPI(
        title="Fiscal AI Assistant",
        lifespan=lifespan,
        # A redirect would be built with the scheme seen behind the proxy (http).
        redirect_slashes=False,
        docs_url="/docs" if docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs else None,
    )
    install_error_handlers(app)
    for module in (health, auth, conversations, files, feedback, sources):
        app.include_router(module.router)

    # The last one added is the outermost.
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=MAX_BODY_BYTES)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["Content-Disposition", "X-Request-ID"],
        max_age=600,
    )
    app.add_middleware(RequestContextMiddleware)
    return app
