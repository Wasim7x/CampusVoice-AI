from fastapi import APIRouter

from app.schemas.chat import ChatRequest, ChatResponse
from app.services.mock_responder import mock_reply

router = APIRouter(tags=["chat"])


@router.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    """One conversation turn. Stage 1 returns mock replies; Stage 3 swaps in the AI agent here."""
    return ChatResponse(session_id=request.session_id, reply=mock_reply(request.message), source="mock")
