"""POST /api/stt: transcribe a short recording with the server's STT provider (Groq Whisper).

The request body is the raw audio (e.g. Content-Type: audio/webm), not a multipart form, so no
extra form-parsing dependency is needed. Only used when STT_PROVIDER=groq_whisper; in browser mode
the page uses the browser's own speech recognition and never calls this endpoint.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from starlette.concurrency import run_in_threadpool

from app.core.errors import AppError
from app.schemas.chat import SESSION_ID_PATTERN
from app.schemas.stt import TranscriptResponse
from app.services.stt import AUDIO_TYPES, MAX_AUDIO_BYTES

router = APIRouter(tags=["speech"])


@router.post(
    "/stt",
    response_model=TranscriptResponse,
    openapi_extra={"requestBody": {"required": True, "content": {t: {"schema": {"type": "string", "format": "binary"}} for t in AUDIO_TYPES}}},
)
async def transcribe(
    request: Request,
    language: Annotated[
        Literal["auto", "en", "hi", "hinglish"],
        Query(description="Spoken language, or auto (default) to let Whisper detect it"),
    ] = "auto",
    session_id: Annotated[
        str | None,
        Query(min_length=8, max_length=64, pattern=SESSION_ID_PATTERN,
              description="The chat session, so names from Mira's last reply can guide the spelling"),
    ] = None,
) -> TranscriptResponse:
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in AUDIO_TYPES:
        raise AppError("Please send the recording as audio (for example audio/webm).", code="unsupported_audio_type", status_code=415)

    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_AUDIO_BYTES:
        raise AppError("That recording is too long. Please keep it under a minute.", code="audio_too_large", status_code=413)
    audio = await request.body()
    if len(audio) > MAX_AUDIO_BYTES:
        raise AppError("That recording is too long. Please keep it under a minute.", code="audio_too_large", status_code=413)
    if not audio:
        raise AppError("The recording was empty. Please try again.", code="empty_audio", status_code=422)

    context = request.app.state.sessions.last_reply(session_id) if session_id else ""
    # The provider call is blocking network I/O: run it in a worker thread, not on the event loop.
    result = await run_in_threadpool(request.app.state.stt.transcribe, audio, content_type, language, context)
    return TranscriptResponse(**vars(result))
