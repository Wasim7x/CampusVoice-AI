"""Provider-neutral types for talking to an LLM.

ChatMessage, ToolCall and LLMResponse use the OpenAI chat-completions shape, because Groq and
Gemini (through its OpenAI-compatible endpoint) both accept it.

Errors subclass AppError, so the API's existing error handler turns them into a 503 with a message
that is safe to show a student. `detail` holds the technical reason, for server logs only. No
error ever contains the API key.
"""

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from app.core.errors import AppError

Role = Literal["system", "user", "assistant", "tool"]
# "auto": the model decides; "none": no tools (the agent's last round); "required": it must call
# one (the agent's first round while a ticket is being collected).
ToolChoice = Literal["auto", "none", "required"]

# Who to tell when a call has to wait before retrying (for example Groq's free plan asking for 20 s
# after a busy minute). The agent sets it for the duration of one turn, so the chat page can say
# "waiting about 20 s" instead of looking frozen. A context variable rather than a parameter keeps
# the provider interface (and every test fake) unchanged; it is per thread, so turns don't mix.
wait_listener: ContextVar[Callable[[float], None] | None] = ContextVar("llm_wait_listener", default=None)


def notify_wait(seconds: float) -> None:
    listener = wait_listener.get()
    if listener is not None:
        try:
            listener(seconds)
        except Exception:  # a broken listener must never break the LLM call
            pass


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON text exactly as the model wrote it; validated later by the tool layer


@dataclass
class ChatMessage:
    role: Role
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None  # set on role="tool" messages: which call this result answers

    def to_openai(self) -> dict[str, Any]:
        message: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.tool_calls:
            message["tool_calls"] = [
                {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}
                for c in self.tool_calls
            ]
        if self.tool_call_id:
            message["tool_call_id"] = self.tool_call_id
        return message


@dataclass
class LLMResponse:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str | None = None


class LLMProvider(Protocol):
    name: str

    def complete(
        self,
        messages: list[ChatMessage],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: ToolChoice = "auto",
    ) -> LLMResponse: ...


# ---------- errors ----------

class LLMError(AppError):
    code = "llm_error"
    user_message = "The AI assistant is temporarily unavailable. Please try again in a moment."

    def __init__(self, detail: str = "") -> None:
        super().__init__(self.user_message, code=self.code, status_code=503)
        self.detail = detail  # for logs only


class LLMNotConfiguredError(LLMError):
    code = "llm_not_configured"
    user_message = (
        "The AI assistant is not configured yet. Please ask the administrator to set the "
        "LLM provider, model and API key."
    )


class LLMAuthError(LLMError):
    code = "llm_auth_error"
    user_message = "The AI assistant could not sign in to its provider. Please ask the administrator to check the API key."


class LLMConfigError(LLMError):
    code = "llm_config_error"
    user_message = "The AI assistant is misconfigured (the selected model may be unavailable). Please ask the administrator to check LLM_MODEL."


class LLMRateLimitError(LLMError):
    code = "llm_rate_limited"
    user_message = (
        "Mira is getting more questions than the AI service allows right now. "
        "Please try again in about a minute."
    )

    def __init__(self, detail: str = "", retry_after: float | None = None) -> None:
        super().__init__(detail)
        self.retry_after = retry_after
        if retry_after is not None and retry_after > 0:
            self.message = (
                "Mira is getting more questions than the AI service allows right now. "
                f"Please try again in {_friendly_duration(retry_after)}."
            )


def _friendly_duration(seconds: float) -> str:
    """'about 40 seconds', 'about 3 minutes', 'about 5 hours' (rounded up, never 'about 0')."""
    if seconds < 90:
        return f"about {max(5, int(-(-seconds // 5) * 5))} seconds"
    if seconds < 90 * 60:
        return f"about {int(-(-seconds // 60))} minutes"
    return f"about {int(-(-seconds // 3600))} hours"


class LLMUnavailableError(LLMError):
    code = "llm_unavailable"


class LLMBadResponseError(LLMError):
    code = "llm_bad_response"
    user_message = "Sorry, I had trouble answering that. Could you rephrase your question?"
