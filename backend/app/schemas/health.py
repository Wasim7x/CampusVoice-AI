from typing import Literal

from pydantic import BaseModel


class LLMStatus(BaseModel):
    provider: str
    model: str
    ready: bool


class STTStatus(BaseModel):
    provider: str  # "browser" (Web Speech API in the page) or "groq_whisper" (upload to /api/stt)
    ready: bool


class DatabaseStatus(BaseModel):
    ready: bool


class KnowledgeStatus(BaseModel):
    placement_records: int | None  # None = the file could not be loaded
    faqs: int | None


class GmailHealth(BaseModel):
    ready: bool  # notification emails can be sent (Gmail connected); details: /api/config/gmail/status
    admin_email_set: bool


class Limits(BaseModel):
    max_message_chars: int
    max_recording_seconds: int


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    app: str
    version: str
    environment: str
    database: DatabaseStatus
    llm: LLMStatus
    stt: STTStatus
    knowledge: KnowledgeStatus
    gmail: GmailHealth
    limits: Limits
    warnings: list[str]
