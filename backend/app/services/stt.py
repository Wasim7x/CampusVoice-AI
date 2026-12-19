"""Server-side speech-to-text with Groq Whisper (used when STT_PROVIDER=groq_whisper).

The browser records audio and uploads it to POST /api/stt. This module sends it to Groq's
OpenAI-compatible transcription endpoint and judges how trustworthy the result is. The text then
goes back to the browser, where the student can correct it before sending it to the normal chat
pipeline: there is no separate voice-only AI path.

Language handling (Whisper uses ISO-639-1 codes):
- Auto (the default for Mira's voice mode) -> no code: Whisper detects the spoken language itself.
  Whisper sometimes writes Hindi speech in Urdu (Arabic) script, which the student can't check and
  the language detector can't read, so that one case is transcribed again with "hi" (Devanagari).
- English -> "en", Hindi -> "hi".
- Hinglish -> no code (Whisper detects it), plus a Roman-script Hinglish example prompt that nudges
  it towards Roman letters. Forcing "en" on Hindi speech tends to produce an English
  *translation*, and forcing "hi" gives Devanagari. Mixed speech is best-effort, never guaranteed.

Context: Whisper's prompt is read as the text that came just before the audio, so names in it are
spelled the same way in the transcript. The prompt is the domain words above plus the names from
Mira's latest reply in this conversation (companies and roles she just listed), so "the one at Demo
Vision AI" comes back with that spelling. Only names, never whole sentences: a sentence in the old
language would push Whisper towards that language when the student switches.

Quality check (from Whisper's verbose_json output):
- no_speech_prob: how likely a segment is silence or noise. A high value means "nothing was said".
- avg_logprob: how sure the model was about its words. A low value means a probable mishearing.
- compression_ratio: very high values mean repeated text, a known Whisper failure mode.
- Whisper sometimes "hears" stock phrases in silence ("Thank you for watching"), so those are
  treated as no speech when the audio also looks silent.
A "low" result is still returned, with a warning, so the student can check it or try again.

Privacy: audio is forwarded to Groq and never stored here. Logs contain only size, duration,
latency and the confidence level, never the transcript.
"""

import logging
import re
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from app.core.config import Settings
from app.core.errors import AppError
from app.schemas.chat import MAX_MESSAGE_CHARS

logger = logging.getLogger("campusconnect.stt")

VoiceLanguage = Literal["auto", "en", "hi", "hinglish"]
Confidence = Literal["high", "low", "none"]

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
MAX_RECORDING_SECONDS = 60  # the page stops recording after this; also told to the browser via /api/health
MAX_AUDIO_BYTES = 5 * 1024 * 1024  # a 60-second browser recording is far smaller (~0.5 MB)
MIN_AUDIO_BYTES = 500
RETRY_DELAY_SECONDS = 1.0

# Content types browsers produce (MediaRecorder) or a user might upload, mapped to a file extension
# Groq accepts. Parameters such as ";codecs=opus" are ignored.
AUDIO_TYPES = {
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mp4": "mp4",
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/flac": "flac",
}

WHISPER_LANGUAGE: dict[VoiceLanguage, str | None] = {"auto": None, "en": "en", "hi": "hi", "hinglish": None}
WHISPER_PROMPTS: dict[VoiceLanguage, str] = {
    # Domain words only, no language: the prompt must not push Whisper towards one language or script.
    "auto": "Campus helpdesk: placements, internships, CGPA, eligibility, the 2027 batch, support ticket.",
    "en": "Campus helpdesk question about placements, internships, CGPA, the 2027 batch or a support ticket.",
    "hi": "कैंपस हेल्पडेस्क: प्लेसमेंट, इंटर्नशिप, CGPA, 2027 बैच या सपोर्ट टिकट के बारे में सवाल।",
    "hinglish": "Mujhe placement ke baare mein jaankari chahiye. 2027 batch ke liye internship hai kya? Ticket bana do.",
}

NO_SPEECH_THRESHOLD = 0.6  # mean no_speech_prob above this: treat as silence
LOW_LOGPROB_THRESHOLD = -1.0  # mean avg_logprob below this: probably misheard
HIGH_COMPRESSION_THRESHOLD = 2.4  # repeated text
_ARABIC_SCRIPT = re.compile(r"[\u0600-\u06FF\u0750-\u077F]")
KNOWN_SILENCE_PHRASES = {
    "thank you", "thank you for watching", "thanks for watching", "please subscribe", "subscribe",
    "you", "bye", "thank you so much", "subtitles by the amara org community",
    "धन्यवाद", "शुक्रिया",
}


@dataclass
class Transcript:
    text: str
    confidence: Confidence
    language: VoiceLanguage
    detected_language: str | None = None
    duration_seconds: float | None = None
    warning: str | None = None


# ---------- errors (all user-safe; technical detail goes to logs only) ----------

class STTError(AppError):
    code = "stt_error"
    status = 503
    user_message = "Voice input isn't working right now. Please try again in a moment or type your question."

    def __init__(self, detail: str = "", message: str | None = None) -> None:
        super().__init__(message or self.user_message, code=self.code, status_code=self.status)
        self.detail = detail


class STTNotEnabledError(STTError):
    code = "stt_not_enabled"
    status = 409
    user_message = "Server voice transcription is turned off (STT_PROVIDER=browser). The browser does the speech recognition."


class STTNotConfiguredError(STTError):
    code = "stt_not_configured"
    user_message = "Voice transcription is not set up on the server yet. Please type your question."


class STTAuthError(STTError):
    code = "stt_auth_error"
    user_message = "Voice transcription is not set up correctly on the server. Please type your question."


class STTRateLimitError(STTError):
    code = "stt_rate_limited"
    user_message = "Voice input is busy right now. Please wait a moment and try again, or type your question."


class STTUnavailableError(STTError):
    code = "stt_unavailable"


class STTBadAudioError(STTError):
    code = "stt_bad_audio"
    status = 422
    user_message = "I couldn't process that recording. Please try again or type your question."


# ---------- context ----------

# Runs of capitalised words ("Demo Vision AI", "Data Analyst Intern", "Demo Analytics Co.") and
# acronyms ("CGPA", "NLP"). A dot ends a name unless it belongs to a company abbreviation.
_WORD = r"(?:(?:Co|Ltd|Inc|Pvt|Corp)\.|[A-Z][\w/&-]*)"
_NAME = re.compile(rf"\b{_WORD}(?:\s+{_WORD})*")
# Capitalised only because they start a sentence: not names.
_SENTENCE_WORDS = {
    "a", "also", "an", "and", "but", "can", "do", "does", "for", "hello", "here", "here's", "hi", "i", "i'm",
    "if", "it", "it's", "its", "my", "no", "ok", "okay", "please", "so", "sure", "thanks", "that", "the",
    "there", "there's", "this", "what", "when", "which", "would", "yes", "you", "your",
}
_NOT_NAMES = {"DEMO", "DEMO DATA"}  # the sample-data label in replies
MAX_CONTEXT_NAMES = 10
MAX_CONTEXT_CHARS = 250


def context_names(reply: str) -> list[str]:
    """Names from Mira's reply worth spelling right in the next transcript (in order, no repeats)."""
    names: list[str] = []
    for match in _NAME.findall(reply or ""):
        words = match.split()
        while words and words[0].lower() in _SENTENCE_WORDS:
            words.pop(0)  # "Your CGPA" -> "CGPA"
        name = " ".join(words)
        if not name or name in _NOT_NAMES or (len(words) == 1 and not name.isupper()):  # one ordinary capitalised word
            continue
        if name not in names and sum(len(n) + 2 for n in names) + len(name) <= MAX_CONTEXT_CHARS:
            names.append(name)
        if len(names) >= MAX_CONTEXT_NAMES:
            break
    return names


def whisper_prompt(language: VoiceLanguage, context: str = "") -> str:
    names = context_names(context)
    return WHISPER_PROMPTS[language] + (f" {', '.join(names)}." if names else "")


# ---------- quality ----------

def _normalize_phrase(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def assess(data: dict[str, Any]) -> tuple[str, Confidence, str | None]:
    """Turn Whisper's verbose_json into (text, confidence, warning)."""
    text = " ".join((data.get("text") or "").split())
    segments = [s for s in data.get("segments") or [] if isinstance(s, dict)]
    no_speech = statistics.fmean([float(s.get("no_speech_prob", 0.0)) for s in segments]) if segments else 0.0
    logprob = statistics.fmean([float(s.get("avg_logprob", 0.0)) for s in segments]) if segments else 0.0
    compression = max([float(s.get("compression_ratio", 0.0)) for s in segments], default=0.0)
    stock_phrase = _normalize_phrase(text) in KNOWN_SILENCE_PHRASES

    if not text or no_speech > NO_SPEECH_THRESHOLD or (stock_phrase and no_speech > 0.3):
        return "", "none", "I didn't catch any speech. Please try again closer to the microphone, or type your question."

    warning = None
    if len(text) > MAX_MESSAGE_CHARS:
        text = text[:MAX_MESSAGE_CHARS].rstrip()
        warning = f"Your message was long, so only the first {MAX_MESSAGE_CHARS} characters were kept. Please check it."
    if stock_phrase or logprob < LOW_LOGPROB_THRESHOLD or no_speech > 0.4 or compression > HIGH_COMPRESSION_THRESHOLD:
        return text, "low", "I may not have heard that correctly. Please check the text, edit it, or try again."
    return text, "high", warning


# ---------- client ----------

class WhisperSTT:
    """Groq Whisper over its OpenAI-compatible /audio/transcriptions endpoint (plain httpx)."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str = GROQ_BASE_URL,
        timeout_seconds: float = 30.0,
        max_retries: int = 1,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.model = model
        self._url = base_url.rstrip("/") + "/audio/transcriptions"
        self._api_key = api_key
        self._max_retries = max_retries
        self._sleep = sleep
        self._client = httpx.Client(timeout=timeout_seconds, transport=transport)

    def __repr__(self) -> str:  # never show the key
        return f"<WhisperSTT model={self.model}>"

    def close(self) -> None:
        self._client.close()

    def transcribe(self, audio: bytes, content_type: str, language: VoiceLanguage, context: str = "") -> Transcript:
        """`context`: Mira's latest reply in this conversation; its names go into Whisper's prompt."""
        extension = AUDIO_TYPES.get(content_type)
        if extension is None:
            raise STTBadAudioError(f"unsupported content type {content_type!r}",
                                   "That audio format isn't supported. Please try again or type your question.")
        if len(audio) < MIN_AUDIO_BYTES:
            return Transcript(text="", confidence="none", language=language,
                              warning="The recording was too short. Please hold the button a little longer.")

        form = {"model": self.model, "response_format": "verbose_json", "temperature": "0",
                "prompt": whisper_prompt(language, context)}
        if WHISPER_LANGUAGE[language]:
            form["language"] = WHISPER_LANGUAGE[language]

        started = time.perf_counter()
        file = (f"recording.{extension}", audio, content_type)
        data = self._post_with_retry(form, file)
        if language == "auto" and _ARABIC_SCRIPT.search(data.get("text") or ""):
            logger.info("STT auto: Hindi/Urdu speech came back in Arabic script; transcribing again as Hindi")
            data = self._post_with_retry({**form, "language": "hi", "prompt": whisper_prompt("hi", context)}, file)
        text, confidence, warning = assess(data)
        duration = data.get("duration")
        logger.info(
            "STT %s: %d bytes, %.1fs audio, %.0f ms, confidence=%s",
            self.model, len(audio), float(duration or 0), (time.perf_counter() - started) * 1000, confidence,
        )
        return Transcript(
            text=text, confidence=confidence, language=language,
            detected_language=data.get("language"),
            duration_seconds=float(duration) if isinstance(duration, (int, float)) else None,
            warning=warning,
        )

    def _post_with_retry(self, form: dict[str, str], file: tuple[str, bytes, str]) -> dict[str, Any]:
        attempt = 0
        while True:
            try:
                response = self._client.post(
                    self._url, data=form, files={"file": file},
                    headers={"Authorization": f"Bearer {self._api_key}"},
                )
            except httpx.TimeoutException:
                error: STTError = STTUnavailableError("request timed out")
            except httpx.HTTPError as exc:
                error = STTUnavailableError(f"network error ({type(exc).__name__})")
            else:
                if response.status_code == 200:
                    try:
                        data = response.json()
                    except ValueError:
                        raise STTUnavailableError("response body was not JSON") from None
                    if not isinstance(data, dict):
                        raise STTUnavailableError("response was not a JSON object")
                    return data
                error = _error_for(response)

            if isinstance(error, (STTRateLimitError, STTUnavailableError)) and attempt < self._max_retries:
                attempt += 1
                logger.warning("STT call failed (%s); retrying", error.detail)
                self._sleep(RETRY_DELAY_SECONDS)
                continue
            logger.warning("STT call failed: %s", error.detail)
            raise error


def _error_for(response: httpx.Response) -> STTError:
    status = response.status_code
    detail = f"HTTP {status}"
    try:
        err = response.json().get("error", {})
        if isinstance(err, dict) and (err.get("code") or err.get("type")):
            detail += f" ({err.get('code') or err.get('type')})"
    except ValueError:
        pass
    if status in (401, 403, 404):  # bad key, or the model name doesn't exist
        return STTAuthError(detail)
    if status == 429:
        return STTRateLimitError(detail)
    if status >= 500:
        return STTUnavailableError(detail)
    return STTBadAudioError(detail)  # 400/413/422: the provider could not use this audio


class DisabledSTT:
    """Used when the server should not transcribe: browser mode, or Whisper without a key."""

    def __init__(self, error: STTError) -> None:
        self._error = error

    def transcribe(self, audio: bytes, content_type: str, language: VoiceLanguage, context: str = "") -> Transcript:
        raise self._error


def create_stt_service(settings: Settings) -> WhisperSTT | DisabledSTT:
    if settings.stt_provider == "browser":
        return DisabledSTT(STTNotEnabledError("STT_PROVIDER=browser"))
    if not settings.stt_ready:
        return DisabledSTT(STTNotConfiguredError("GROQ_API_KEY or STT_MODEL missing"))
    return WhisperSTT(
        api_key=settings.groq_api_key.get_secret_value(),  # type: ignore[union-attr]  (checked by stt_ready)
        model=settings.stt_model.strip(),
        base_url=settings.stt_base_url.strip() or GROQ_BASE_URL,
        timeout_seconds=settings.stt_timeout_seconds,
    )
