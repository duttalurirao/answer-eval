"""Application settings, read from environment variables (and .env locally).

Every service imports `get_settings()` instead of reading os.environ directly,
so configuration is typed, validated at start-up and documented in one place.

Two database identities:
- the *owner* (POSTGRES_USER) runs migrations and owns the tables;
- the *app role* (APP_DB_USER) is what the API and pipeline connect as. It is not
  the owner and not a superuser, so row-level security always applies to it.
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

    app_db_user: str = "answer_eval_app"
    app_db_password: SecretStr = SecretStr("change-me-local-app")

    redis_url: str = "redis://localhost:6379/0"

    s3_endpoint_url: str | None = "http://localhost:9000"
    s3_access_key: str = "local-access-key"
    s3_secret_key: SecretStr = SecretStr("change-me-local-storage")
    s3_bucket_scripts: str = "scripts"

    temporal_host: str = "localhost:7233"
    temporal_namespace: str = "default"

    def _url(self, driver: str, user: str, password: SecretStr, db: str | None = None) -> str:
        return (
            f"postgresql+{driver}://{user}:{password.get_secret_value()}"
            f"@{self.postgres_host}:{self.postgres_port}/{db or self.postgres_db}"
        )

    @property
    def database_url(self) -> str:
        """Async URL used by the API and pipeline (app role, RLS enforced)."""
        return self._url("asyncpg", self.app_db_user, self.app_db_password)

    @property
    def migration_database_url(self) -> str:
        """Sync URL used by Alembic migrations and admin scripts (table owner)."""
        return self._url("psycopg", self.postgres_user, self.postgres_password)

    def admin_url_for(self, db: str) -> str:
        """Sync owner URL for another database (used by tests and admin scripts)."""
        return self._url("psycopg", self.postgres_user, self.postgres_password, db)


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings, loaded once."""
    return Settings()
