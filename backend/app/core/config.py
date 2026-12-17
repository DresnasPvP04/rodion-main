"""Application settings. Every environment variable the backend reads is declared here."""

from functools import lru_cache
from typing import Literal, Self

from pydantic import SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ConfigError(RuntimeError):
    """Raised at startup when the configuration is incomplete or inconsistent."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"), extra="ignore", env_ignore_empty=True
    )

    env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"

    database_url: str
    qdrant_url: str
    qdrant_api_key: SecretStr | None = None
    qdrant_collection_alias: str = "fiscal_corpus"

    llm_provider: Literal["gemini", "fake"] = "gemini"
    gemini_api_key: SecretStr | None = None
    gemini_model: str | None = None
    embedding_model: str | None = None
    embedding_dimensions: int = 1536
    # A file in which ingestion keeps the vectors it has computed, so an interrupted or repeated
    # ingestion does not pay for them twice. Empty: no cache.
    embedding_cache_path: str | None = None

    storage_backend: Literal["s3", "local"] = "local"
    local_storage_path: str = "./data/storage"
    s3_endpoint: str | None = None
    s3_bucket: str | None = None
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None
    s3_region: str = "auto"
    s3_addressing_style: Literal["auto", "virtual", "path"] = "auto"

    jwt_secret: SecretStr
    cors_origins: str = "http://localhost:5173"
    registration_mode: Literal["open", "invite", "closed"] = "invite"
    invite_code: SecretStr | None = None
    # The header in which the platform's proxy writes the caller's address, when there is one.
    # Empty: the address of the connection is used. Never name a header a caller can set.
    client_ip_header: str | None = None

    daily_message_limit: int = 100
    user_storage_mb: int = 200
    max_tool_iterations: int = 6
    turn_timeout_seconds: float = 180
    allow_unverified_rules: bool | None = None

    @field_validator("database_url")
    @classmethod
    def _async_driver(cls, value: str) -> str:
        """Hosting providers hand out `postgres(ql)://` URLs; SQLAlchemy needs the async driver."""
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return "postgresql+asyncpg://" + value.removeprefix(prefix)
        return value

    @model_validator(mode="after")
    def _check_consistency(self) -> Self:
        missing: list[str] = []
        if self.llm_provider == "gemini":
            for name in ("gemini_api_key", "gemini_model", "embedding_model"):
                if not getattr(self, name):
                    missing.append(f"{name.upper()} (required when LLM_PROVIDER=gemini)")
        if self.storage_backend == "s3":
            for name in ("s3_endpoint", "s3_bucket", "s3_access_key_id", "s3_secret_access_key"):
                if not getattr(self, name):
                    missing.append(f"{name.upper()} (required when STORAGE_BACKEND=s3)")
        if self.registration_mode == "invite" and not self.invite_code:
            missing.append("INVITE_CODE (required when REGISTRATION_MODE=invite)")
        if missing:
            raise ValueError("missing: " + "; ".join(missing))
        if len(self.jwt_secret.get_secret_value()) < 32:
            raise ValueError("JWT_SECRET must be at least 32 characters long")
        if self.env == "production" and "change-me" in self.jwt_secret.get_secret_value():
            raise ValueError("JWT_SECRET still has the example value; generate a new one")
        return self

    @property
    def unverified_rules_allowed(self) -> bool:
        """Allowed outside production unless set explicitly."""
        if self.allow_unverified_rules is None:
            return self.env != "production"
        return self.allow_unverified_rules

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]


def load_settings(**overrides: object) -> Settings:
    """Build settings, turning pydantic's report into one readable message without input values."""
    try:
        return Settings(**overrides)  # type: ignore[arg-type]
    except ValidationError as exc:
        problems = [
            (".".join(str(p) for p in e["loc"]).upper() + ": " if e["loc"] else "") + e["msg"]
            for e in exc.errors()
        ]
        raise ConfigError("Invalid configuration:\n  - " + "\n  - ".join(problems)) from None


@lru_cache
def get_settings() -> Settings:
    return load_settings()
