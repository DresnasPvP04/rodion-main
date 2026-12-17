"""One error type for the HTTP layer and the single response shape `{"error": {code, message}}`."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import InterfaceError, OperationalError
from starlette.exceptions import HTTPException

from app.storage.interface import StorageError

logger = logging.getLogger(__name__)


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str, headers: dict[str, str] | None = None):
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers


def not_found(what: str = "Ressource") -> AppError:
    return AppError(404, "not_found", f"{what} introuvable.")


def error_body(code: str, message: str) -> dict[str, dict[str, str]]:
    return {"error": {"code": code, "message": message}}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(error_body(exc.code, exc.message), exc.status, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Field names and reasons only: the rejected input may contain a password.
        details = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'] if p != 'body')}: {e['msg']}" for e in exc.errors()
        )
        return JSONResponse(error_body("validation_error", details or "Requête invalide."), 422)

    @app.exception_handler(HTTPException)
    async def _http(_: Request, exc: HTTPException) -> JSONResponse:
        codes = {401: "unauthorized", 404: "not_found", 405: "method_not_allowed"}
        # The framework's own errors, in the language of every other message.
        messages = {
            400: "Requête illisible.",
            404: "Adresse inconnue.",
            405: "Méthode non autorisée.",
        }
        return JSONResponse(
            error_body(
                codes.get(exc.status_code, "http_error"),
                messages.get(exc.status_code, str(exc.detail)),
            ),
            exc.status_code,
            headers=exc.headers,
        )

    @app.exception_handler(StorageError)
    async def _storage(_: Request, exc: StorageError) -> JSONResponse:
        logger.error("storage_failed", exc_info=exc)
        message = "Le stockage des fichiers est momentanément indisponible. Réessayez plus tard."
        return JSONResponse(error_body("storage_unavailable", message), 503)

    async def _database(_: Request, exc: Exception) -> JSONResponse:
        logger.error("database_unreachable", extra={"error_type": type(exc).__name__})
        message = "Service momentanément indisponible. Réessayez dans un instant."
        return JSONResponse(error_body("service_unavailable", message), 503)

    # A refused connection arrives as it is; one lost while in use is wrapped by SQLAlchemy.
    for unreachable in (ConnectionError, InterfaceError, OperationalError):
        app.add_exception_handler(unreachable, _database)

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        logger.error("unhandled_exception", exc_info=exc)
        return JSONResponse(error_body("internal_error", "Erreur interne du serveur."), 500)
