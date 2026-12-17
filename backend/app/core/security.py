"""Password hashing, access tokens and login throttling."""

import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

TOKEN_LIFETIME = timedelta(hours=24)
_hasher = PasswordHasher()
# Verified when the account does not exist, so both cases take the same time.
_DUMMY_HASH = _hasher.hash("not-a-real-password")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        _hasher.verify(password_hash or _DUMMY_HASH, password)
    except (VerificationError, InvalidHashError):
        return False
    return password_hash is not None


def create_access_token(user_id: uuid.UUID, secret: str) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {"sub": str(user_id), "iat": now, "exp": now + TOKEN_LIFETIME}, secret, algorithm="HS256"
    )


def read_access_token(token: str, secret: str) -> uuid.UUID | None:
    try:
        claims = jwt.decode(
            token, secret, algorithms=["HS256"], options={"require": ["exp", "sub"]}
        )
        return uuid.UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError):
        return None


def client_address(peer: str | None, forwarded: str | None) -> str:
    """The address that failed attempts are counted against.

    `forwarded` is the value of the header named by CLIENT_IP_HEADER. A proxy that appends to a
    list writes its own observation last; anything before it may come from the caller.
    """
    last = (forwarded or "").rsplit(",", 1)[-1].strip()
    return (last or peer or "?")[:64]


class LoginThrottle:
    """Sliding-window counter of failed sign-ins, kept in memory.

    This is sufficient while the API runs as a single replica (§15). With more replicas the
    counters have to move to PostgreSQL.
    """

    MAX_KEYS = 20_000

    def __init__(self, window_seconds: float = 900) -> None:
        self.window = window_seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _recent(self, key: str) -> deque[float]:
        entries = self._failures[key]
        cutoff = time.monotonic() - self.window
        while entries and entries[0] < cutoff:
            entries.popleft()
        return entries

    def blocked(self, limits: dict[str, int]) -> bool:
        blocked = False
        for key, limit in limits.items():
            if len(self._recent(key)) >= limit:
                blocked = True
            elif not self._failures[key]:
                del self._failures[key]
        return blocked

    def record_failure(self, *keys: str) -> None:
        if len(self._failures) > self.MAX_KEYS:
            # Keys are otherwise only dropped when they are looked at again.
            for key in list(self._failures):
                if not self._recent(key):
                    del self._failures[key]
        for key in keys:
            self._recent(key).append(time.monotonic())

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)
