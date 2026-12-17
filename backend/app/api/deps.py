from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.turn import TurnService
from app.core.errors import AppError
from app.core.security import read_access_token
from app.db.models import User
from app.db.repositories import UserRepo
from app.services import Services

_bearer = HTTPBearer(auto_error=False)


def get_services(request: Request) -> Services:
    return request.app.state.services


def get_turns(request: Request) -> TurnService:
    return request.app.state.turns


ServicesDep = Annotated[Services, Depends(get_services)]
TurnsDep = Annotated[TurnService, Depends(get_turns)]


async def get_db(services: ServicesDep) -> AsyncIterator[AsyncSession]:
    """Endpoints commit explicitly, before the response is sent."""
    async with services.session_factory() as db:
        yield db


DbDep = Annotated[AsyncSession, Depends(get_db)]


async def get_current_user(
    services: ServicesDep,
    db: DbDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    secret = services.settings.jwt_secret.get_secret_value()
    user_id = read_access_token(credentials.credentials, secret) if credentials else None
    user = await UserRepo(db).get(user_id) if user_id else None
    # Gives the connection back to the pool: a streamed answer keeps this request open for long.
    await db.commit()
    if user is None:
        raise AppError(
            401, "unauthorized", "Connexion requise.", headers={"WWW-Authenticate": "Bearer"}
        )
    return user


UserDep = Annotated[User, Depends(get_current_user)]
