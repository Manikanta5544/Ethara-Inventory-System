from functools import lru_cache
from typing import List

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    APP_NAME: str = "Ethara Inventory & Order Management System"
    APP_VERSION: str = "1.0.0"
    ENVIRONMENT: str = "development"
    API_V1_PREFIX: str = "/api/v1"
    LOG_LEVEL: str = "INFO"

    DATABASE_URL: str = (
        "postgresql+psycopg2://user:pass@localhost:5432/inventory_db"
    )
    # Comma-separated list of allowed browser origins (the deployed frontend URL).
    FRONTEND_URL: str = "http://localhost:5173"

    # Optional direct (non-pooled) connection used only by Alembic migrations.
    # Poolers such as Neon's "-pooler" host are for the app, not for DDL.
    DIRECT_DATABASE_URL: str | None = None

    # Connection pool. Defaults suit a single long-lived container talking to
    # a pooled Postgres endpoint (e.g. Neon's "-pooler" host).
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 5
    DB_POOL_RECYCLE_SECONDS: int = 300
    DB_CONNECT_TIMEOUT_SECONDS: int = 15

    # Public-demo protection: max write requests (POST/PUT/PATCH/DELETE) per
    # client IP per minute. 0 disables the limiter.
    WRITE_RATE_LIMIT_PER_MINUTE: int = 0

    @field_validator("DATABASE_URL", "DIRECT_DATABASE_URL")
    @classmethod
    def normalize_database_url(cls, value: str | None) -> str | None:
        # Managed providers hand out "postgres://" or "postgresql://"; this app
        # uses the psycopg2 driver explicitly.
        if value is None:
            return value
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return "postgresql+psycopg2://" + value[len(prefix):]
        return value

    @property
    def migration_database_url(self) -> str:
        return self.DIRECT_DATABASE_URL or self.DATABASE_URL

    @property
    def cors_origins(self) -> List[str]:
        return [o.strip().rstrip("/") for o in self.FRONTEND_URL.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.lower() == "production"

    @model_validator(mode="after")
    def validate_production(self) -> "Settings":
        """Fail fast on unsafe production configuration instead of serving it."""
        if not self.is_production:
            return self
        problems: list[str] = []
        for origin in self.cors_origins:
            if origin == "*" or "localhost" in origin or "127.0.0.1" in origin:
                problems.append(
                    f"FRONTEND_URL contains '{origin}'; set it to the deployed frontend origin"
                )
        if "user:pass@" in self.DATABASE_URL:
            problems.append("DATABASE_URL still has the placeholder credentials")
        if problems:
            raise ValueError("Unsafe production configuration: " + "; ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
