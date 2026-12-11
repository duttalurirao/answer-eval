"""Provider adapters: Anthropic Messages API, Gemini generateContent, and a fake.

Plain HTTPS via httpx (no vendor SDKs), so requests are easy to audit and test.
"""

import base64
from collections.abc import Callable

import httpx

from gateway.core import LLMRequest, ProviderError, ProviderResult

RETRYABLE_STATUS = {408, 409, 429, 500, 502, 503, 504, 529}
JSON_INSTRUCTION = "\n\nRespond with a single JSON object only. No prose, no markdown code fences."


def _raise_for_status(response: httpx.Response, provider: str) -> None:
    if response.status_code < 400:
        return
    raise ProviderError(
        f"{provider} returned HTTP {response.status_code}: {response.text[:300]}",
        retryable=response.status_code in RETRYABLE_STATUS,
        code=f"http_{response.status_code}",
    )


async def _post(
    client: httpx.AsyncClient,
    provider: str,
    url: str,
    headers: dict[str, str],
    json: dict[str, object],
) -> httpx.Response:
    try:
        response = await client.post(url, headers=headers, json=json)
    except httpx.TimeoutException as err:
        raise ProviderError(f"{provider} timed out", retryable=True, code="timeout") from err
    except httpx.TransportError as err:
        raise ProviderError(
            f"{provider} unreachable: {err}", retryable=True, code="network"
        ) from err
    _raise_for_status(response, provider)
    return response


class AnthropicProvider:
    URL = "https://api.anthropic.com/v1/messages"
    VERSION = "2023-06-01"

    def __init__(self, api_key: str, client: httpx.AsyncClient) -> None:
        self._key = api_key
        self._client = client

    async def complete(self, model: str, request: LLMRequest) -> ProviderResult:
        content: list[dict[str, object]] = [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": image.media_type,
                    "data": base64.b64encode(image.data).decode(),
                },
            }
            for image in request.images
        ]
        content.append({"type": "text", "text": request.text})
        system = request.system + (JSON_INSTRUCTION if request.json_output else "")
        response = await _post(
            self._client,
            "anthropic",
            url=self.URL,
            headers={"x-api-key": self._key, "anthropic-version": self.VERSION},
            json={
                "model": model,
                "max_tokens": request.max_output_tokens,
                "system": system,
                "messages": [{"role": "user", "content": content}],
            },
        )
        body = response.json()
        text = "".join(
            b.get("text", "") for b in body.get("content", []) if b.get("type") == "text"
        )
        usage = body.get("usage", {})
        cached = int(usage.get("cache_read_input_tokens") or 0)
        return ProviderResult(
            text=text,
            # Anthropic reports cache reads separately from input_tokens.
            input_tokens=int(usage.get("input_tokens") or 0) + cached,
            output_tokens=int(usage.get("output_tokens") or 0),
            cached_input_tokens=cached,
        )


class GeminiProvider:
    URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def __init__(self, api_key: str, client: httpx.AsyncClient) -> None:
        self._key = api_key
        self._client = client

    async def complete(self, model: str, request: LLMRequest) -> ProviderResult:
        parts: list[dict[str, object]] = [
            {
                "inline_data": {
                    "mime_type": image.media_type,
                    "data": base64.b64encode(image.data).decode(),
                }
            }
            for image in request.images
        ]
        parts.append({"text": request.text})
        generation: dict[str, object] = {"maxOutputTokens": request.max_output_tokens}
        if request.json_output:
            generation["responseMimeType"] = "application/json"
        response = await _post(
            self._client,
            "gemini",
            url=self.URL.format(model=model),
            headers={"x-goog-api-key": self._key},
            json={
                "systemInstruction": {"parts": [{"text": request.system}]},
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": generation,
            },
        )
        body = response.json()
        candidates = body.get("candidates") or []
        if not candidates:
            reason = body.get("promptFeedback", {}).get("blockReason", "no candidates")
            raise ProviderError(
                f"gemini returned no answer: {reason}", retryable=False, code="refused"
            )
        parts_out = candidates[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts_out if not p.get("thought"))
        usage = body.get("usageMetadata", {})
        return ProviderResult(
            text=text,
            input_tokens=int(usage.get("promptTokenCount") or 0),
            # Thinking tokens are billed as output.
            output_tokens=int(usage.get("candidatesTokenCount") or 0)
            + int(usage.get("thoughtsTokenCount") or 0),
            cached_input_tokens=int(usage.get("cachedContentTokenCount") or 0),
        )


Responder = Callable[[LLMRequest], str]


class FakeProvider:
    """Scripted responses for tests and dry runs: no network, no cost.

    `responders` maps a request purpose (agent name) to a function returning the
    raw text the model would have returned.
    """

    def __init__(self, responders: dict[str, Responder]) -> None:
        self.responders = responders
        self.requests: list[LLMRequest] = []

    async def complete(self, model: str, request: LLMRequest) -> ProviderResult:
        self.requests.append(request)
        responder = self.responders.get(request.purpose)
        if responder is None:
            raise ProviderError(
                f"No fake responder for {request.purpose!r}", retryable=False, code="fake_missing"
            )
        text = responder(request)
        return ProviderResult(
            text=text, input_tokens=len(request.text) // 4, output_tokens=len(text) // 4
        )
