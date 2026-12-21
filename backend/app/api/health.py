from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app import __version__
from app.api.deps import get_app_settings
from app.core.config import Settings
from app.database.session import database_is_reachable
from app.schemas.chat import MAX_MESSAGE_CHARS
from app.services.stt import MAX_RECORDING_SECONDS
from app.schemas.health import (
    DatabaseStatus,
    GmailHealth,
    HealthResponse,
    KnowledgeStatus,
    Limits,
    LLMStatus,
    STTStatus,
)

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health(request: Request, settings: Annotated[Settings, Depends(get_app_settings)]) -> HealthResponse:
    """Liveness check plus a summary of configuration. Reports *whether* keys exist, never their values."""
    state = request.app.state
    db_ready = database_is_reachable(state.engine)
    placement_count = state.placements.record_count()
    faq_count = state.faqs.count()

    warnings = settings.config_warnings()
    # Details of a broken data file go to the server log only; the public endpoint just names the file.
    if placement_count is None:
        warnings.append("Placement records could not be loaded; check the server log.")
    if faq_count is None:
        warnings.append("FAQs could not be loaded; check the server log.")

    all_ready = db_ready and placement_count is not None and faq_count is not None
    return HealthResponse(
        status="ok" if all_ready else "degraded",
        app="CampusConnect",
        version=__version__,
        environment=settings.app_env,
        database=DatabaseStatus(ready=db_ready),
        llm=LLMStatus(provider=settings.llm_provider, model=settings.llm_model, ready=settings.llm_ready),
        stt=STTStatus(provider=settings.stt_provider, ready=settings.stt_ready),
        knowledge=KnowledgeStatus(placement_records=placement_count, faqs=faq_count),
        # Optional: email being off never makes the app "degraded"; tickets are created without it.
        gmail=GmailHealth(ready=state.gmail.setup.credentials is not None,
                          admin_email_set=state.gmail.setup.admin_email is not None),
        limits=Limits(max_message_chars=MAX_MESSAGE_CHARS, max_recording_seconds=MAX_RECORDING_SECONDS),
        warnings=warnings,
    )
