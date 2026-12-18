from typing import Literal

from pydantic import BaseModel


class LLMStatus(BaseModel):
    provider: str
    model: str
    ready: bool


class STTStatus(BaseModel):
    provider: str


class Limits(BaseModel):
    max_message_chars: int


class HealthResponse(BaseModel):
    status: Literal["ok"]
    app: str
    version: str
    environment: str
    llm: LLMStatus
    stt: STTStatus
    limits: Limits
    warnings: list[str]
