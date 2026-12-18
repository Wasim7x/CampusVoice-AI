from typing import Literal

from pydantic import BaseModel


class LLMStatus(BaseModel):
    provider: str
    model: str
    ready: bool


class STTStatus(BaseModel):
    provider: str


class DatabaseStatus(BaseModel):
    ready: bool


class KnowledgeStatus(BaseModel):
    placement_records: int | None  # None = the file could not be loaded
    faqs: int | None


class Limits(BaseModel):
    max_message_chars: int


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    app: str
    version: str
    environment: str
    database: DatabaseStatus
    llm: LLMStatus
    stt: STTStatus
    knowledge: KnowledgeStatus
    limits: Limits
    warnings: list[str]
