"""One HTTP client for any OpenAI-compatible chat-completions API (Groq, Gemini).

Why plain httpx instead of vendor SDKs: both providers accept the same request shape, so ~100
lines cover both. There are no extra dependencies, and every request and error is visible here.

Reliability:
- Timeouts (LLM_TIMEOUT_SECONDS) stop a slow provider from freezing the chat.
- One retry for temporary failures (rate limit, 5xx, timeout, network), with a short wait. For a
  rate limit the wait is the one the provider asks for (Retry-After), up to 15 seconds.
- Permanent failures (bad key, unknown model) are not retried, because retrying cannot fix them.

Privacy: the API key is only placed in the Authorization header. Error details logged here
include the status code and the provider's error type, never the request or response bodies
(they contain the student's messages).
"""

import json
import logging
import time
from collections.abc import Callable
from typing import Any, Literal

import httpx

from app.services.llm.base import (
    ChatMessage,
    LLMAuthError,
    LLMBadResponseError,
    LLMConfigError,
    LLMError,
    LLMRateLimitError,
    LLMResponse,
    LLMUnavailableError,
    ToolCall,
)

logger = logging.getLogger("campusconnect.llm")

PROVIDER_BASE_URLS = {
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
}

RETRY_DELAY_SECONDS = 1.0
# Free tiers limit input tokens per minute. Every call sends the system prompt and tool definitions
# (about 4,000 tokens), so on Groq's free plan the second call of a tool question is often told to
# wait 5-15 s (measured in the Stage 10 live run). Waiting that long is better than failing the
# question; the page allows 60 s per answer.
MAX_RETRY_AFTER_SECONDS = 15.0


class OpenAICompatibleProvider:
    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        api_key: str,
        model: str,
        temperature: float = 0.2,
        max_tokens: int = 1024,
        timeout_seconds: float = 20.0,
        max_retries: int = 1,
        transport: httpx.BaseTransport | None = None,  # tests inject a fake transport
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.name = name
        self.model = model
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._api_key = api_key
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._max_retries = max_retries
        self._sleep = sleep
        self._client = httpx.Client(timeout=timeout_seconds, transport=transport)

    def __repr__(self) -> str:  # never show the key
        return f"<OpenAICompatibleProvider {self.name} model={self.model}>"

    def close(self) -> None:
        self._client.close()

    # ---------- public ----------

    def complete(
        self,
        messages: list[ChatMessage],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Literal["auto", "none"] = "auto",
    ) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [m.to_openai() for m in messages],
            "temperature": self._temperature,
            "max_tokens": self._max_tokens,
        }
        if tools:  # some providers reject tool_choice when no tools are sent
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice

        started = time.perf_counter()
        data = self._post_with_retry(payload)
        response = self._parse(data)
        logger.info(
            "LLM %s/%s answered in %.0f ms (tool_calls=%d, finish=%s)",
            self.name, self.model, (time.perf_counter() - started) * 1000,
            len(response.tool_calls), response.finish_reason,
        )
        return response

    # ---------- HTTP ----------

    def _post_with_retry(self, payload: dict[str, Any]) -> dict[str, Any]:
        attempt = 0
        while True:
            delay = RETRY_DELAY_SECONDS
            try:
                http_response = self._client.post(
                    self._url, json=payload, headers={"Authorization": f"Bearer {self._api_key}"}
                )
            except httpx.TimeoutException:
                error: LLMError = LLMUnavailableError(f"{self.name}: request timed out")
            except httpx.HTTPError as exc:
                error = LLMUnavailableError(f"{self.name}: network error ({type(exc).__name__})")
            else:
                if http_response.status_code == 200:
                    try:
                        return http_response.json()
                    except ValueError:
                        raise LLMBadResponseError(f"{self.name}: response body was not JSON") from None
                error = self._error_for(http_response)
                delay = self._retry_after(http_response) or delay

            retryable = isinstance(error, (LLMRateLimitError, LLMUnavailableError))
            if retryable and attempt < self._max_retries:
                attempt += 1
                logger.warning("LLM call failed (%s); retrying in %.1fs", error.detail, delay)
                self._sleep(delay)
                continue
            logger.warning("LLM call failed: %s", error.detail)
            raise error

    def _error_for(self, response: httpx.Response) -> LLMError:
        status = response.status_code
        error_type = ""
        try:
            err = response.json().get("error", {})
            if isinstance(err, dict):  # log only the type/code, never the message (may quote user text)
                error_type = str(err.get("code") or err.get("type") or err.get("status") or "")
        except ValueError:
            pass
        detail = f"{self.name}: HTTP {status}{f' ({error_type})' if error_type else ''}"

        if status in (401, 403):
            return LLMAuthError(detail)
        if status == 404 or error_type in ("model_not_found", "model_decommissioned"):
            return LLMConfigError(detail)
        if status == 429:
            return LLMRateLimitError(detail)
        if status >= 500:
            return LLMUnavailableError(detail)
        return LLMBadResponseError(detail)  # e.g. 400 "tool_use_failed": the model produced a broken tool call

    @staticmethod
    def _retry_after(response: httpx.Response) -> float | None:
        value = response.headers.get("retry-after")
        try:
            return min(float(value), MAX_RETRY_AFTER_SECONDS) if value else None
        except ValueError:
            return None

    # ---------- parsing ----------

    def _parse(self, data: dict[str, Any]) -> LLMResponse:
        try:
            choice = data["choices"][0]
            message = choice["message"]
        except (KeyError, IndexError, TypeError):
            raise LLMBadResponseError(f"{self.name}: response had no choices") from None

        tool_calls: list[ToolCall] = []
        for index, raw in enumerate(message.get("tool_calls") or []):
            function = (raw or {}).get("function") or {}
            name = function.get("name")
            if not name:
                raise LLMBadResponseError(f"{self.name}: tool call without a function name")
            arguments = function.get("arguments")
            if isinstance(arguments, dict):  # a few providers send an object instead of a JSON string
                arguments = json.dumps(arguments)
            tool_calls.append(ToolCall(id=raw.get("id") or f"call_{index}", name=name, arguments=arguments or "{}"))

        content = message.get("content")
        if isinstance(content, list):  # content given as parts: keep the text parts
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        return LLMResponse(content=content, tool_calls=tool_calls, finish_reason=choice.get("finish_reason"))
