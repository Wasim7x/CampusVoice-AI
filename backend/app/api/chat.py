from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response, status

from app.api.deps import get_agent, get_session_store
from app.schemas.chat import SESSION_ID_PATTERN, ChatRequest, ChatResponse, PendingTicketSummary, ToolEvent
from app.services.agent import Agent
from app.services.session_store import SessionStore
from app.services.speech_text import to_speech_text

router = APIRouter(tags=["chat"])


@router.post("/chat", response_model=ChatResponse)
def chat(
    request: ChatRequest,
    agent: Annotated[Agent, Depends(get_agent)],
    sessions: Annotated[SessionStore, Depends(get_session_store)],
) -> ChatResponse:
    """One conversation turn. Provider failures become a 503 with a student-safe message."""
    with sessions.turn(request.session_id) as session:
        result = agent.run_turn(session, request.message, input_mode=request.input_mode)
    return ChatResponse(
        session_id=request.session_id,
        reply=result.reply,
        source="mock" if agent.llm.name == "mock" else "agent",
        language=result.language,
        speech_text=to_speech_text(result.reply, result.language),
        events=[ToolEvent(tool=e.tool, ok=e.ok, data=e.data, error=e.error) for e in result.events],
        pending_ticket=PendingTicketSummary(**result.pending_ticket) if result.pending_ticket else None,
    )


@router.delete("/chat/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def clear_session(
    session_id: Annotated[str, Path(min_length=8, max_length=64, pattern=SESSION_ID_PATTERN)],
    sessions: Annotated[SessionStore, Depends(get_session_store)],
) -> Response:
    """Forget a conversation: its history and any pending ticket draft. Idempotent."""
    sessions.clear(session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
