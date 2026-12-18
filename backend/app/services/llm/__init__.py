"""LLM provider layer.

The agent talks to `LLMProvider` (base.py) and never to a vendor directly. Switching between Groq
and Gemini is a `.env` change; adding another vendor means one new class here.
"""

from app.services.llm.base import (
    ChatMessage,
    LLMAuthError,
    LLMBadResponseError,
    LLMConfigError,
    LLMError,
    LLMNotConfiguredError,
    LLMProvider,
    LLMRateLimitError,
    LLMResponse,
    LLMUnavailableError,
    ToolCall,
)
from app.services.llm.factory import create_llm_provider

__all__ = [
    "ChatMessage", "LLMAuthError", "LLMBadResponseError", "LLMConfigError", "LLMError",
    "LLMNotConfiguredError", "LLMProvider", "LLMRateLimitError", "LLMResponse",
    "LLMUnavailableError", "ToolCall", "create_llm_provider",
]
