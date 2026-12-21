import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Response, status
from fastapi.responses import StreamingResponse

from app.api.deps import get_agent, get_session_store
from app.core.errors import AppError
from app.schemas.chat import (
    SESSION_ID_PATTERN,
    ChatRequest,
    ChatResponse,
    PendingTicketSummary,
    TicketFormDetails,
    ToolEvent,
)
from app.services.agent import Agent, AgentResult
from app.services.session_store import SessionStore
from app.services.speech_text import to_speech_text

logger = logging.getLogger(__name__)

router = APIRouter(tags=["chat"])

INTERNAL_ERROR = {"code": "internal_error", "message": "Something went wrong on our side. Please try again."}


def build_response(request: ChatRequest, agent: Agent, result: AgentResult) -> ChatResponse:
    return ChatResponse(
        session_id=request.session_id,
        reply=result.reply,
        source="mock" if agent.llm.name == "mock" else "agent",
        language=result.language,
        language_reason=result.language_reason,
        speech_text=to_speech_text(result.reply, result.language),
        events=[ToolEvent(tool=e.tool, ok=e.ok, data=e.data, error=e.error) for e in result.events],
        pending_ticket=PendingTicketSummary(**result.pending_ticket) if result.pending_ticket else None,
        expects=result.expects,
        ticket_choice=TicketFormDetails(**result.ticket_choice) if result.ticket_choice is not None else None,
        ticket_form=TicketFormDetails(**result.ticket_form) if result.ticket_form is not None else None,
    )


@router.post("/chat", response_model=ChatResponse)
def chat(
    request: ChatRequest,
    agent: Annotated[Agent, Depends(get_agent)],
    sessions: Annotated[SessionStore, Depends(get_session_store)],
) -> ChatResponse:
    """One conversation turn. Provider failures become a 503 with a student-safe message."""
    with sessions.turn(request.session_id) as session:
        result = agent.run_turn(session, request.message, input_mode=request.input_mode,
                                speech_uncertain=request.speech_uncertain)
    return build_response(request, agent, result)


@router.post(
    "/chat/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/x-ndjson": {}}, "description": "One JSON object per line"}},
)
async def chat_stream(
    request: ChatRequest,
    agent: Annotated[Agent, Depends(get_agent)],
    sessions: Annotated[SessionStore, Depends(get_session_store)],
) -> StreamingResponse:
    """The same turn as POST /chat, reported step by step so the page can say what is happening.

    The response is newline-delimited JSON:

        {"type": "tool", "tool": "search_placement_records"}    (zero or more, as tools start)
        {"type": "wait", "seconds": 20}    (zero or more: the AI service asked us to wait, e.g.
                                            its per-minute limit; the server retries by itself)
        {"type": "result", "data": {...same body as POST /chat...}}
        or {"type": "error", "error": {"code": "...", "message": "..."}}

    A busy session or an invalid request is refused with a normal 409/422 before streaming starts.
    Errors after that arrive as an "error" line, because the HTTP status has already been sent.
    """
    loop = asyncio.get_running_loop()
    events: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    def emit(event: dict[str, Any]) -> None:
        try:
            loop.call_soon_threadsafe(events.put_nowait, event)
        except RuntimeError:  # the server is shutting down; nobody is listening any more
            pass

    def run() -> None:
        try:
            result = agent.run_turn(
                session,
                request.message,
                input_mode=request.input_mode,
                on_tool=lambda name: emit({"type": "tool", "tool": name}),
                on_wait=lambda seconds: emit({"type": "wait", "seconds": max(1, round(seconds))}),
                speech_uncertain=request.speech_uncertain,
            )
            final = {"type": "result", "data": build_response(request, agent, result).model_dump(mode="json")}
        except AppError as exc:
            final = {"type": "error", "error": {"code": exc.code, "message": exc.message}}
        except Exception:
            logger.exception("Unhandled error in a streamed chat turn")
            final = {"type": "error", "error": INTERNAL_ERROR}
        finally:
            sessions.release(session)  # even if the student closed the page mid-answer
        emit(final)

    session = sessions.acquire(request.session_id)  # 409 now, while a status code can still be sent
    try:
        loop.run_in_executor(None, run)
    except BaseException:
        sessions.release(session)  # the turn never started: don't leave the session locked
        raise

    async def lines() -> AsyncIterator[str]:
        while True:
            event = await events.get()
            yield json.dumps(event, ensure_ascii=False) + "\n"
            if event["type"] in ("result", "error"):
                return

    return StreamingResponse(
        lines(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
    )


@router.delete("/chat/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def clear_session(
    session_id: Annotated[str, Path(min_length=8, max_length=64, pattern=SESSION_ID_PATTERN)],
    sessions: Annotated[SessionStore, Depends(get_session_store)],
) -> Response:
    """Forget a conversation: its history and any pending ticket draft. Idempotent."""
    sessions.clear(session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/chat/sessions/{session_id}/ticket-draft", status_code=status.HTTP_204_NO_CONTENT)
def discard_ticket_draft(
    session_id: Annotated[str, Path(min_length=8, max_length=64, pattern=SESSION_ID_PATTERN)],
    sessions: Annotated[SessionStore, Depends(get_session_store)],
) -> Response:
    """The student cancelled the ticket form: forget the ticket details collected in this
    conversation, as cancel_support_ticket does, so Mira doesn't carry on asking for them.
    The conversation itself is kept. Idempotent; 409 while Mira is answering a message."""
    with sessions.turn(session_id) as session:
        session.pending_ticket = None
        session.ticket_draft = None
    return Response(status_code=status.HTTP_204_NO_CONTENT)
