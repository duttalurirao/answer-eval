"""Gateway tests. No network: httpx.MockTransport stands in for the providers."""

import base64
import json
from decimal import Decimal

import httpx
import pytest

from gateway import (
    AnthropicProvider,
    FakeProvider,
    Gateway,
    GatewayConfig,
    GeminiProvider,
    ImagePart,
    LLMRequest,
    ProviderError,
)

PNG = ImagePart(media_type="image/png", data=b"\x89PNG-bytes")


def request(alias: str = "grader-a-easy", **kw: object) -> LLMRequest:
    return LLMRequest(alias=alias, purpose="grade", system="You grade.", text="Answer: x", **kw)  # type: ignore[arg-type]


def client(handler: httpx.MockTransport) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=handler)


# --- Config ---------------------------------------------------------------


def test_shipped_config_is_valid() -> None:
    config = GatewayConfig.load()
    assert config.resolve("full", "grader-a-hard").model == "claude-opus-5-5"
    assert config.resolve("dev", "grader-b-hard").provider == "gemini"


def test_config_rejects_same_vendor_graders() -> None:
    raw = GatewayConfig.load().model_dump()
    raw["modes"]["full"]["grader-b-easy"] = "claude-sonnet"  # A is also Claude
    with pytest.raises(ValueError, match="share vendor"):
        GatewayConfig.model_validate(raw).check()


def test_config_rejects_unknown_model() -> None:
    raw = GatewayConfig.load().model_dump()
    raw["modes"]["dev"]["adjudicator"] = "gpt-nonexistent"
    with pytest.raises(ValueError, match="unknown model"):
        GatewayConfig.model_validate(raw).check()


# --- Anthropic ----------------------------------------------------------------


async def test_anthropic_request_and_cost() -> None:
    seen: dict[str, object] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["headers"] = dict(req.headers)
        seen["body"] = json.loads(req.content)
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": '{"ok": true}'}],
                "usage": {"input_tokens": 1000, "output_tokens": 200, "cache_read_input_tokens": 0},
            },
        )

    gw = Gateway(
        "full",
        {"anthropic": AnthropicProvider("sk-test", client(httpx.MockTransport(handler)))},
    )
    response = await gw.complete(request(images=[PNG]))

    body = seen["body"]
    assert isinstance(body, dict)
    assert body["model"] == "claude-haiku-5-5"
    image, text = body["messages"][0]["content"]
    assert image["source"]["data"] == base64.b64encode(PNG.data).decode()
    assert text == {"type": "text", "text": "Answer: x"}
    assert "JSON object only" in body["system"]
    headers = seen["headers"]
    assert isinstance(headers, dict) and headers["x-api-key"] == "sk-test"
    assert response.text == '{"ok": true}'
    # Haiku: 1000 * 0.10 + 200 * 0.50 per million
    assert response.cost_usd == Decimal("0.000200")


# --- Gemini -------------------------------------------------------------------


async def test_gemini_request_skips_thoughts_and_bills_them() -> None:
    seen: dict[str, object] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["body"] = json.loads(req.content)
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "thinking...", "thought": True},
                                {"text": '{"ok": 1}'},
                            ]
                        }
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 2000,
                    "candidatesTokenCount": 100,
                    "thoughtsTokenCount": 300,
                },
            },
        )

    gw = Gateway("full", {"gemini": GeminiProvider("g-test", client(httpx.MockTransport(handler)))})
    response = await gw.complete(request("grader-b-easy", images=[PNG]))

    assert str(seen["url"]).endswith("/models/gemini-3.1-flash-lite:generateContent")
    body = seen["body"]
    assert isinstance(body, dict)
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert response.text == '{"ok": 1}'
    assert response.output_tokens == 400
    # 2000 * 0.25 + 400 * 1.50 per million
    assert response.cost_usd == Decimal("0.001100")


async def test_gemini_refusal_is_not_retried() -> None:
    calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}})

    gw = Gateway("full", {"gemini": GeminiProvider("g", client(httpx.MockTransport(handler)))})
    with pytest.raises(ProviderError, match="SAFETY"):
        await gw.complete(request("grader-b-easy"))
    assert calls == 1


# --- Retries ----------------------------------------------------------------------


async def test_rate_limits_are_retried_then_succeed() -> None:
    calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls < 3:
            return httpx.Response(429, text="slow down")
        return httpx.Response(200, json={"content": [{"type": "text", "text": "{}"}], "usage": {}})

    gw = Gateway(
        "full",
        {"anthropic": AnthropicProvider("k", client(httpx.MockTransport(handler)))},
        backoff_seconds=0,
    )
    assert (await gw.complete(request())).text == "{}"
    assert calls == 3


async def test_bad_request_is_not_retried() -> None:
    calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400, text="bad")

    gw = Gateway(
        "full",
        {"anthropic": AnthropicProvider("k", client(httpx.MockTransport(handler)))},
        backoff_seconds=0,
    )
    with pytest.raises(ProviderError) as err:
        await gw.complete(request())
    assert err.value.code == "http_400" and calls == 1


async def test_missing_provider_is_a_clear_error() -> None:
    gw = Gateway("full", {})
    with pytest.raises(ProviderError, match="missing API key"):
        await gw.complete(request())


async def test_fake_provider_is_free() -> None:
    fake = FakeProvider({"grade": lambda r: '{"marks": 1}'})
    response = await Gateway("fake", {"fake": fake}).complete(request())
    assert response.text == '{"marks": 1}' and response.cost_usd == 0
    assert fake.requests[0].alias == "grader-a-easy"
