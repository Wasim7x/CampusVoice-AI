from typing import Literal

from pydantic import BaseModel


class TranscriptResponse(BaseModel):
    """What the browser gets back after uploading a recording.

    The text is NOT sent to the assistant automatically: the page puts it in the message box so
    the student can check and correct it first.
    """

    text: str
    # high: looks reliable. low: probably misheard (warning explains). none: no speech detected.
    confidence: Literal["high", "low", "none"]
    language: Literal["auto", "en", "hi", "hinglish"]  # what was asked for; "auto" = detected
    detected_language: str | None = None
    duration_seconds: float | None = None
    warning: str | None = None
