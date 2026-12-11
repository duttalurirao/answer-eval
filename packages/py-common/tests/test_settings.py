import pytest

from common.settings import Settings


def test_database_url_is_built_from_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POSTGRES_USER", "u")
    monkeypatch.setenv("POSTGRES_PASSWORD", "p")
    monkeypatch.setenv("POSTGRES_HOST", "db")
    monkeypatch.setenv("POSTGRES_PORT", "6543")
    monkeypatch.setenv("POSTGRES_DB", "d")
    settings = Settings(_env_file=None)
    assert settings.database_url == "postgresql+asyncpg://u:p@db:6543/d"


def test_secrets_are_not_shown_in_repr() -> None:
    settings = Settings(_env_file=None, postgres_password="top-secret")
    assert "top-secret" not in repr(settings)


def test_invalid_env_is_rejected() -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, app_env="prod-typo")
