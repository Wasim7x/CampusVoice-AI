"""Providers used when no real LLM is available.

- MockLLMProvider: LLM_PROVIDER=mock. Placeholder replies so the app runs without an API key. It
  goes through the same agent pipeline as a real model, so there is no separate code path. It even
  follows the reply-language line the agent put in the system prompt, like a real model would.
- UnconfiguredLLMProvider: a real provider was selected but its key or model is missing. Every call
  fails with a clear "not configured" error rather than silently falling back to mock replies.
"""

from typing import Any, Literal

from app.services.language import Language
from app.services.llm.base import ChatMessage, LLMNotConfiguredError, LLMResponse
from app.services.mock_responder import mock_reply
from app.services.prompt_builder import LANGUAGE_RULES


def _reply_language(messages: list[ChatMessage]) -> Language:
    system = next((m.content for m in messages if m.role == "system"), "") or ""
    for language in ("hi", "hinglish"):
        if LANGUAGE_RULES[language] in system:
            return language
    return "en"


class MockLLMProvider:
    name = "mock"

    def complete(
        self,
        messages: list[ChatMessage],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Literal["auto", "none"] = "auto",
    ) -> LLMResponse:
        last_user = next((m.content for m in reversed(messages) if m.role == "user"), "") or ""
        return LLMResponse(content=mock_reply(last_user, _reply_language(messages)), finish_reason="stop")


class UnconfiguredLLMProvider:
    def __init__(self, name: str, problems: list[str]) -> None:
        self.name = name
        self._problems = problems

    def complete(
        self,
        messages: list[ChatMessage],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Literal["auto", "none"] = "auto",
    ) -> LLMResponse:
        raise LLMNotConfiguredError("; ".join(self._problems) or f"{self.name} is not configured")
