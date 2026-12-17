import asyncio
import hmac

from fastapi import APIRouter, Request
from sqlalchemy.exc import IntegrityError

from app.api.deps import DbDep, ServicesDep, UserDep
from app.api.schemas import LoginIn, RegisterIn, TokenOut, UserOut
from app.core.errors import AppError
from app.core.security import (
    client_address,
    create_access_token,
    hash_password,
    verify_password,
)
from app.db.models import User
from app.db.repositories import UserRepo, normalize_email
from app.services import Services

router = APIRouter(prefix="/auth", tags=["auth"])

FAILURES_PER_EMAIL = 8
FAILURES_PER_ADDRESS = 40


def _token(user: User, services: Services) -> TokenOut:
    secret = services.settings.jwt_secret.get_secret_value()
    return TokenOut(
        access_token=create_access_token(user.id, secret), user=UserOut.model_validate(user)
    )


def _address(request: Request, services: Services) -> str:
    header = services.settings.client_ip_header
    return client_address(
        request.client.host if request.client else None,
        request.headers.get(header) if header else None,
    )


def _throttled() -> AppError:
    return AppError(429, "too_many_attempts", "Trop de tentatives. Réessayez dans 15 minutes.")


@router.post("/register", status_code=201)
async def register(
    body: RegisterIn, request: Request, services: ServicesDep, db: DbDep
) -> TokenOut:
    settings = services.settings
    if settings.registration_mode == "closed":
        raise AppError(403, "registration_closed", "Les inscriptions sont fermées.")
    if settings.registration_mode == "invite":
        address = f"invite:{_address(request, services)}"
        if services.throttle.blocked({address: FAILURES_PER_ADDRESS}):
            raise _throttled()
        expected = settings.invite_code.get_secret_value() if settings.invite_code else ""
        if not hmac.compare_digest((body.invite_code or "").encode(), expected.encode()):
            services.throttle.record_failure(address)
            raise AppError(403, "invalid_invite_code", "Code d'invitation incorrect.")
    password_hash = await asyncio.to_thread(hash_password, body.password)
    try:
        user = await UserRepo(db).create(body.email, password_hash)
        await db.commit()
    except IntegrityError:
        raise AppError(409, "email_taken", "Un compte existe déjà avec cette adresse.") from None
    return _token(user, services)


@router.post("/login")
async def login(body: LoginIn, request: Request, services: ServicesDep, db: DbDep) -> TokenOut:
    by_email = f"email:{normalize_email(body.email)}"
    by_address = f"address:{_address(request, services)}"
    if services.throttle.blocked({by_email: FAILURES_PER_EMAIL, by_address: FAILURES_PER_ADDRESS}):
        raise _throttled()
    user = await UserRepo(db).by_email(body.email)
    valid = await asyncio.to_thread(
        verify_password, body.password, user.password_hash if user else None
    )
    if user is None or not valid:
        services.throttle.record_failure(by_email, by_address)
        raise AppError(401, "invalid_credentials", "Adresse ou mot de passe incorrect.")
    services.throttle.reset(by_email)
    return _token(user, services)


@router.get("/me")
async def me(user: UserDep) -> UserOut:
    return UserOut.model_validate(user)
