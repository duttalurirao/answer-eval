"""The gateway: the only code that talks to model providers (CLAUDE.md, ADR 0008).

Callers build an `LLMRequest` naming a logical alias. The gateway resolves the
alias for the active mode, calls the provider with retries, and returns an
`LLMResponse` with token counts and cost. It never sees database rows or student
identity; callers are responsible for sending only pseudonymised content.
"""

import asyncio
import time
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Literal, Protocol

import yaml
from pydantic import BaseModel, Field

Mode = Literal["fake", "dev", "full"]
CONFIG_PATH = Path(__file__).with_name("models.yaml")


class ImagePart(BaseModel):
    media_type: Literal["image/png", "image/jpeg"]
    data: bytes


class LLMRequest(BaseModel):
    alias: str
    purpose: str  # agent name, used by the fake provider and for logging
    system: str
    text: str
    images: list[ImagePart] = []
    max_output_tokens: int = Field(default=4096, gt=0)
    json_output: bool = True


class ProviderResult(BaseModel):
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0


class LLMResponse(BaseModel):
    alias: str
    provider: str
    model: str
    text: str
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int
    cost_usd: Decimal
    latency_ms: int


class ModelSpec(BaseModel):
    provider: Literal["anthropic", "gemini", "fake"]
    model: str
    input_per_mtok: Decimal
    output_per_mtok: Decimal
    cached_input_per_mtok: Decimal

    def cost(self, result: ProviderResult) -> Decimal:
        uncached = max(result.input_tokens - result.cached_input_tokens, 0)
        total = (
            uncached * self.input_per_mtok
            + result.cached_input_tokens * self.cached_input_per_mtok
            + result.output_tokens * self.output_per_mtok
        ) / Decimal(1_000_000)
        return total.quantize(Decimal("0.000001"))


class GatewayConfig(BaseModel):
    models: dict[str, ModelSpec]
    modes: dict[str, dict[str, str]]

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "GatewayConfig":
        config = cls.model_validate(yaml.safe_load(path.read_text()))
        config.check()
        return config

    def check(self) -> None:
        """Fail at start-up, not mid-exam, if the config is inconsistent."""
        aliases = {frozenset(m) for m in self.modes.values()}
        if len(aliases) != 1:
            raise ValueError("Every mode must define the same aliases")
        for mode, mapping in self.modes.items():
            for alias, model in mapping.items():
                if model not in self.models:
                    raise ValueError(f"Mode {mode!r} alias {alias!r} uses unknown model {model!r}")
            for kind in ("easy", "medium", "hard"):
                a = self.models[mapping[f"grader-a-{kind}"]].provider
                b = self.models[mapping[f"grader-b-{kind}"]].provider
                if mode != "fake" and a == b:
                    raise ValueError(f"Mode {mode!r}: graders A and B for {kind} share vendor {a}")

    def resolve(self, mode: Mode, alias: str) -> ModelSpec:
        try:
            return self.models[self.modes[mode][alias]]
        except KeyError:
            raise KeyError(f"Unknown alias {alias!r} for mode {mode!r}") from None


class Provider(Protocol):
    async def complete(self, model: str, request: LLMRequest) -> ProviderResult: ...


class ProviderError(Exception):
    def __init__(self, message: str, *, retryable: bool, code: str) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.code = code


class Gateway:
    def __init__(
        self,
        mode: Mode,
        providers: Mapping[str, Provider],
        config: GatewayConfig | None = None,
        max_attempts: int = 3,
        backoff_seconds: float = 2.0,
    ) -> None:
        self.mode = mode
        self.config = config or GatewayConfig.load()
        self.providers = providers
        self.max_attempts = max_attempts
        self.backoff_seconds = backoff_seconds

    def spec_for(self, alias: str) -> ModelSpec:
        return self.config.resolve(self.mode, alias)

    async def complete(self, request: LLMRequest) -> LLMResponse:
        spec = self.spec_for(request.alias)
        provider = self.providers.get(spec.provider)
        if provider is None:
            raise ProviderError(
                f"Provider {spec.provider!r} is not configured (missing API key?)",
                retryable=False,
                code="provider_not_configured",
            )
        started = time.monotonic()
        for attempt in range(1, self.max_attempts + 1):
            try:
                result = await provider.complete(spec.model, request)
                break
            except ProviderError as err:
                if not err.retryable or attempt == self.max_attempts:
                    raise
                await asyncio.sleep(self.backoff_seconds * 2 ** (attempt - 1))
        return LLMResponse(
            alias=request.alias,
            provider=spec.provider,
            model=spec.model,
            text=result.text,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            cached_input_tokens=result.cached_input_tokens,
            cost_usd=spec.cost(result),
            latency_ms=int((time.monotonic() - started) * 1000),
        )
