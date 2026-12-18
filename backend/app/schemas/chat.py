from typing import Literal

from pydantic import BaseModel, Field, field_validator

MAX_MESSAGE_CHARS = 1000


class ChatRequest(BaseModel):
    # The browser generates a random session id (crypto.randomUUID) and keeps it in sessionStorage.
    # From Stage 3 the backend uses it to keep each student's conversation history separate.
    session_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    message: str

    @field_validator("message")
    @classmethod
    def clean_message(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Message cannot be empty.")
        if len(value) > MAX_MESSAGE_CHARS:
            raise ValueError(f"Message is too long (maximum {MAX_MESSAGE_CHARS} characters).")
        return value


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    # "mock" until the real agent is connected in Stage 3, so the UI and tests can tell them apart.
    source: Literal["mock", "agent"]
