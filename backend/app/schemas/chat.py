from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

MAX_MESSAGE_CHARS = 1000
SESSION_ID_PATTERN = r"^[A-Za-z0-9_-]+$"


class ChatRequest(BaseModel):
    # The browser generates a random session id (crypto.randomUUID) and keeps it in sessionStorage.
    # The backend uses it to keep each student's conversation history separate.
    session_id: str = Field(min_length=8, max_length=64, pattern=SESSION_ID_PATTERN)
    message: str
    # "voice" when the text came from speech recognition (the student may have corrected it).
    # Same pipeline either way; the agent is only told that recognition mistakes are possible.
    input_mode: Literal["text", "voice"] = "text"
    # Voice only: the page's speech recognizer was unsure about the words, or the start or end may
    # be missing (the student interrupted Mira, or the recording hit its time limit). The agent is
    # then told to check important details with the student instead of answering on a guess.
    speech_uncertain: bool = False

    @field_validator("message")
    @classmethod
    def clean_message(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Message cannot be empty.")
        if len(value) > MAX_MESSAGE_CHARS:
            raise ValueError(f"Message is too long (maximum {MAX_MESSAGE_CHARS} characters).")
        return value


class ToolEvent(BaseModel):
    """A tool the agent actually ran this turn, with its real result (the UI builds cards from these)."""

    tool: str
    ok: bool
    data: dict[str, Any] | None = None
    error: str | None = None


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    # "mock" when LLM_PROVIDER=mock (placeholder replies), "agent" when a real LLM answered.
    source: Literal["mock", "agent"]
    # The language Mira replied in, detected from the student's latest message (services/language.py).
    language: Literal["en", "hi", "hinglish"]
    # Why: "request" (the student asked, e.g. "Hindi mein samjhao"), "script" (Devanagari),
    # "words" (Hindi / English word evidence), "context" (too short to tell: the conversation's
    # language was kept) or "default" (nothing to go on yet: English).
    language_reason: Literal["request", "script", "words", "context", "default"] = "words"
    events: list[ToolEvent] = []
    # The reply prepared for reading aloud (no markdown, URLs, JSON or emoji; ticket IDs spelled out).
    # The browser speaks this; "reply" is what is shown. Empty when there is nothing to say.
    speech_text: str = ""
    # Present when the agent has drafted a ticket and is asking the student to confirm it.
    # The UI shows these details with Yes / No buttons; the draft itself stays on the server.
    pending_ticket: "PendingTicketSummary | None" = None
    # What Mira's reply asks for while a support ticket is being filled in, taken from the server's
    # ticket state: a detail, or "confirmation" for the summary. Voice mode waits longer for the
    # student to finish a name, an email or a description, which are often said slowly, in parts.
    # While a heard name or email is read back, it is that detail ("yes" or a corrected one may come);
    # "method" when Mira asks whether to use the ticket form or answer here.
    expects: Literal["student_name", "email", "category", "description", "confirmation", "method"] | None = None
    # Present when Mira offers the two ways to give ticket details: the page shows "Fill out a form"
    # and "Fill by speaking" buttons. Holds the details saved so far, which fill in the form.
    ticket_choice: "TicketFormDetails | None" = None
    # Present when the student chose the form: the page opens it, filled in with these details.
    # Nothing is created until the student submits it (POST /api/tickets).
    ticket_form: "TicketFormDetails | None" = None


class TicketFormDetails(BaseModel):
    """Ticket details saved in the conversation so far (any may be missing), to fill in the form."""

    student_name: str | None = None
    email: str | None = None
    category: str | None = None
    description: str | None = None


class PendingTicketSummary(BaseModel):
    student_name: str
    email: str
    category: str
    description: str
    question: str
