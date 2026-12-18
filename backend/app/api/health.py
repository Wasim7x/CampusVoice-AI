from typing import Annotated

from fastapi import APIRouter, Depends

from app import __version__
from app.api.deps import get_app_settings
from app.core.config import Settings
from app.schemas.chat import MAX_MESSAGE_CHARS
from app.schemas.health import HealthResponse, Limits, LLMStatus, STTStatus

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health(settings: Annotated[Settings, Depends(get_app_settings)]) -> HealthResponse:
    """Liveness check plus a summary of configuration. Reports *whether* keys exist, never their values."""
    return HealthResponse(
        status="ok",
        app="CampusConnect",
        version=__version__,
        environment=settings.app_env,
        llm=LLMStatus(provider=settings.llm_provider, model=settings.llm_model, ready=settings.llm_ready),
        stt=STTStatus(provider=settings.stt_provider),
        limits=Limits(max_message_chars=MAX_MESSAGE_CHARS),
        warnings=settings.config_warnings(),
    )
