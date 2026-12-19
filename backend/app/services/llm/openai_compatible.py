"""One HTTP client for any OpenAI-compatible chat-completions API (Groq, Gemini).

Why plain httpx instead of vendor SDKs: both providers accept the same request shape, so ~100
lines cover both. There are no extra dependencies, and every request and error is visible here.

Reliability:
- Timeouts (LLM_TIMEOUT_SECONDS) stop a slow provider from freezing the chat.
- Temporary failures are retried (up to 2 times):
    - rate limit (429): wait exactly as long as the provider asks (Retry-After), up to
      MAX_WAIT_SECONDS. Groq's free plan allows 8,000 tokens per minute, and after a busy minute it
      asks for 5-35 s; retrying sooner would only be refused again.
    - 5xx, timeout, network error: exponential backoff (1 s, then 2 s).
  If the provider asks for a longer wait than MAX_WAIT_SECONDS (for example the daily limit is
  used up), the call fails at once with a message that says roughly when to try again, instead
  of holding the student for minutes. A call never spends more than MAX_CALL_SECONDS in total.
- Before each wait, notify_wait() tells the chat page how long, so it can show it.
- Permanent failures (bad key, unknown model) are not retried, because retrying cannot fix them.
- A broken tool call (400 "tool_use_failed": Groq could not parse the tool call the model wrote)
  is asked for once more, at once. It is a slip in one generated answer, not in the request: in a
  live run on 19 Dec 2026 the same request failed once and then worked.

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
    notify_wait,
)

logger = logging.getLogger("campusconnect.llm")

PROVIDER_BASE_URLS = {
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
}

RETRY_DELAY_SECONDS = 1.0  # first backoff step when the provider does not say how long to wait
# The longest wait worth holding a student for. Groq's free plan (8,000 tokens per minute, measured
# 2026-12-19) asks for up to about 35 s after a busy minute; the page shows the wait and allows
# 120 s per answer.
MAX_WAIT_SECONDS = 35.0
# One call, including every retry and wait: room for one full rate-limit wait, or two attempts
# that each time out (20 s), but never a third.
MAX_CALL_SECONDS = 40.0


def _retry_seconds(response: httpx.Response) -> float | None:
    """How long the provider asks us to wait (the Retry-After header, in seconds), if it says."""
    value = response.headers.get("retry-after")
    if value:
        try:
            return max(0.0, float(value))
        except ValueError:
            return None
    return None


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
        max_retries: int = 2,
        transport: httpx.BaseTransport | None = None,  # tests inject a fake transport
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.name = name
        self.model = model
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._api_key = api_key
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._max_retries = max_retries
        self._sleep = sleep
        self._clock = clock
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
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        # Token counts (never content) make the per-minute limit visible in the server log.
        logger.info(
            "LLM %s/%s answered in %.0f ms (tool_calls=%d, finish=%s, tokens in=%s out=%s)",
            self.name, self.model, (time.perf_counter() - started) * 1000,
            len(response.tool_calls), response.finish_reason,
            usage.get("prompt_tokens", "?"), usage.get("completion_tokens", "?"),
        )
        return response

    # ---------- HTTP ----------

    def _post_with_retry(self, payload: dict[str, Any]) -> dict[str, Any]:
        started = self._clock()
        attempt = 0
        regenerated = False  # one more try after a broken tool call
        while True:
            backoff = RETRY_DELAY_SECONDS * (2 ** attempt)  # 1 s, 2 s, 4 s ...
            asked: float | None = None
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
                asked = _retry_seconds(http_response)
                error = self._error_for(http_response, asked)

            if error.detail.endswith("(tool_use_failed)") and not regenerated:
                regenerated = True
                logger.warning("LLM call failed (%s); asking once more", error.detail)
                continue
            if not isinstance(error, (LLMRateLimitError, LLMUnavailableError)):
                logger.warning("LLM call failed: %s", error.detail)
                raise error
            delay = asked if asked is not None else backoff
            spent = self._clock() - started
            if attempt >= self._max_retries or delay > MAX_WAIT_SECONDS or spent + delay > MAX_CALL_SECONDS:
                # Retrying now would only be refused again, or would hold the student too long:
                # fail with a message that says roughly when to try again.
                if asked is not None and delay > MAX_WAIT_SECONDS:
                    logger.warning("LLM call failed: %s (asked to wait %.0f s: too long, not retrying)", error.detail, asked)
                else:
                    logger.warning("LLM call failed after %d retries: %s", attempt, error.detail)
                raise error
            attempt += 1
            logger.warning("LLM call failed (%s); retry %d in %.1fs", error.detail, attempt, delay)
            notify_wait(delay)
            self._sleep(delay)

    def _error_for(self, response: httpx.Response, retry_after: float | None = None) -> LLMError:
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
            return LLMRateLimitError(detail, retry_after=retry_after)
        if status >= 500:
            return LLMUnavailableError(detail)
        return LLMBadResponseError(detail)  # e.g. 400 "tool_use_failed": the model produced a broken tool call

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
