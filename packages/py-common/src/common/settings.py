"""Application settings, read from environment variables (and .env locally).

Every service imports `get_settings()` instead of reading os.environ directly,
so configuration is typed, validated at start-up and documented in one place.
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["local", "test", "staging", "production"] = "local"
    log_level: str = "INFO"

    postgres_user: str = "answer_eval"
    postgres_password: SecretStr = SecretStr("change-me-local")
    postgres_db: str = "answer_eval"
    postgres_host: str = "localhost"
    postgres_port: int = Field(default=5432, ge=1, le=65535)

    redis_url: str = "redis://localhost:6379/0"

    s3_endpoint_url: str | None = "http://localhost:9000"
    s3_access_key: str = "local-access-key"
    s3_secret_key: SecretStr = SecretStr("change-me-local-storage")
    s3_bucket_scripts: str = "scripts"

    temporal_host: str = "localhost:7233"
    temporal_namespace: str = "default"

    @property
    def database_url(self) -> str:
        """Async SQLAlchemy URL for the operational database."""
        password = self.postgres_password.get_secret_value()
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings, loaded once."""
    return Settings()
