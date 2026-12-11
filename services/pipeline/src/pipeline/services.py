"""Build the gateway and storage from settings."""

import httpx

from common.settings import Settings, get_settings
from common.storage import get_scripts_storage
from gateway import AnthropicProvider, Gateway, GeminiProvider
from gateway.core import Provider
from pipeline.evaluate import Services
from pipeline.fakes import demo_fake_provider


def build_gateway(settings: Settings | None = None) -> Gateway:
    settings = settings or get_settings()
    if settings.llm_mode == "fake":
        return Gateway("fake", {"fake": demo_fake_provider()})

    keys = {
        "ANTHROPIC_API_KEY": settings.anthropic_api_key,
        "GEMINI_API_KEY": settings.gemini_api_key,
    }
    values = {name: key.get_secret_value() if key else "" for name, key in keys.items()}
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise RuntimeError(f"LLM_MODE={settings.llm_mode} needs {' and '.join(missing)} in .env")
    anthropic_key, gemini_key = values["ANTHROPIC_API_KEY"], values["GEMINI_API_KEY"]

    client = httpx.AsyncClient(timeout=settings.llm_timeout_seconds)
    providers: dict[str, Provider] = {
        "anthropic": AnthropicProvider(anthropic_key, client),
        "gemini": GeminiProvider(gemini_key, client),
    }
    return Gateway(settings.llm_mode, providers)


def build_services() -> Services:
    return Services(gateway=build_gateway(), storage=get_scripts_storage())
