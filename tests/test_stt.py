"""Server-side speech-to-text: quality checks, the Whisper client, the /api/stt endpoint and voice
input in chat. httpx.MockTransport stands in for Groq, so no key or network is needed. These tests
check our code; real recognition quality can only be judged with real speech (see the README)."""

import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.stt import (
    MAX_AUDIO_BYTES,
    DisabledSTT,
    STTAuthError,
    STTBadAudioError,
    STTNotConfiguredError,
    STTNotEnabledError,
    STTRateLimitError,
    STTUnavailableError,
    Transcript,
    WhisperSTT,
    assess,
    create_stt_service,
)
from tests.conftest import make_settings
from tests.fakes import ScriptedLLM

KEY = "gsk_TEST_STT_KEY_must_never_leak"
AUDIO = b"\x1aE\xdf\xa3" + b"\x00" * 4000  # looks like a small webm file; content is never decoded here


def verbose(text, no_speech=0.02, logprob=-0.2, compression=1.3, language="english", duration=3.2):
    return {"text": text, "language": language, "duration": duration,
            "segments": [{"text": text, "no_speech_prob": no_speech, "avg_logprob": logprob, "compression_ratio": compression}]}


def make_stt(handler):
    requests, sleeps = [], []

    def recording(request):
        requests.append(request)
        return handler(request)

    stt = WhisperSTT(api_key=KEY, model="whisper-large-v3", base_url="https://stt.test/openai/v1/",
                     transport=httpx.MockTransport(recording), sleep=sleeps.append)
    return stt, requests, sleeps


# ---------- quality assessment ----------

@pytest.mark.parametrize("data, confidence", [
    (verbose("Show AI internships for 2027."), "high"),
    (verbose("2027 batch ke liye AI internship batao"), "high"),
    (verbose("मुझे प्लेसमेंट के लिए कौन से दस्तावेज़ चाहिए?"), "high"),
    (verbose("show a internship for to the 2027", logprob=-1.4), "low"),   # unsure words
    (verbose("ticket ticket ticket ticket", compression=3.1), "low"),       # repetition
    (verbose("Thank you.", no_speech=0.1), "low"),                          # stock phrase, but audio had sound
    (verbose("Thank you for watching!", no_speech=0.45), "none"),           # stock phrase in near-silence
    (verbose("hmm", no_speech=0.85), "none"),                               # silence / noise
    (verbose(""), "none"),
    ({"text": "Hello"}, "high"),                                            # no segments returned
])
def test_assess(data, confidence):
    text, result, warning = assess(data)
    assert result == confidence
    if confidence == "none":
        assert text == "" and "didn't catch any speech" in warning
    if confidence == "low":
        assert "may not have heard that correctly" in warning


def test_assess_truncates_long_transcripts():
    text, confidence, warning = assess(verbose("word " * 400))
    assert len(text) <= 1000
    assert confidence == "high"
    assert "first 1000 characters" in warning


# ---------- Whisper client ----------

@pytest.mark.parametrize("language, expected_code, prompt_snippet", [
    ("en", "en", "placements"),
    ("hi", "hi", "प्लेसमेंट"),
    ("hinglish", None, "jaankari chahiye"),  # no forced language: avoids translation / Devanagari
])
def test_request_shape(language, expected_code, prompt_snippet):
    stt, requests, _ = make_stt(lambda r: httpx.Response(200, json=verbose("ok then")))
    result = stt.transcribe(AUDIO, "audio/webm", language)

    request = requests[0]
    assert str(request.url) == "https://stt.test/openai/v1/audio/transcriptions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    body = request.content.decode("utf-8", errors="replace")
    assert 'name="model"\r\n\r\nwhisper-large-v3' in body
    assert 'name="response_format"\r\n\r\nverbose_json' in body
    assert 'filename="recording.webm"' in body
    assert prompt_snippet in body
    if expected_code:
        assert f'name="language"\r\n\r\n{expected_code}' in body
    else:
        assert 'name="language"' not in body
    assert result == Transcript(text="ok then", confidence="high", language=language,
                                detected_language="english", duration_seconds=3.2, warning=None)


def test_tiny_recording_is_not_uploaded():
    stt, requests, _ = make_stt(lambda r: httpx.Response(200, json=verbose("x")))
    result = stt.transcribe(b"\x00" * 100, "audio/webm", "en")
    assert result.confidence == "none" and requests == []


def test_unsupported_audio_type():
    stt, requests, _ = make_stt(lambda r: httpx.Response(200, json=verbose("x")))
    with pytest.raises(STTBadAudioError):
        stt.transcribe(AUDIO, "video/mp4", "en")
    assert requests == []


@pytest.mark.parametrize("status, error", [(401, STTAuthError), (404, STTAuthError), (400, STTBadAudioError)])
def test_permanent_errors_are_not_retried(status, error):
    stt, requests, sleeps = make_stt(lambda r: httpx.Response(status, json={"error": {"code": "x", "message": "secret details"}}))
    with pytest.raises(error) as excinfo:
        stt.transcribe(AUDIO, "audio/webm", "en")
    assert len(requests) == 1 and sleeps == []
    assert "secret details" not in excinfo.value.message


def test_rate_limit_is_retried_once_then_succeeds():
    responses = [httpx.Response(429, json={"error": {"code": "rate_limit_exceeded"}}), httpx.Response(200, json=verbose("hello there"))]
    stt, requests, sleeps = make_stt(lambda r: responses.pop(0))
    assert stt.transcribe(AUDIO, "audio/webm", "en").text == "hello there"
    assert len(requests) == 2 and sleeps == [1.0]


def test_server_errors_give_up_after_one_retry():
    stt, requests, _ = make_stt(lambda r: httpx.Response(503))
    with pytest.raises(STTUnavailableError):
        stt.transcribe(AUDIO, "audio/webm", "en")
    assert len(requests) == 2


def test_timeout_and_bad_json():
    def timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    stt, _, _ = make_stt(timeout)
    with pytest.raises(STTUnavailableError):
        stt.transcribe(AUDIO, "audio/webm", "en")
    stt, _, _ = make_stt(lambda r: httpx.Response(200, text="<html>"))
    with pytest.raises(STTUnavailableError):
        stt.transcribe(AUDIO, "audio/webm", "en")


def test_logs_never_contain_key_or_transcript(caplog):
    stt, _, _ = make_stt(lambda r: httpx.Response(200, json=verbose("my email is demo.student@example.com")))
    with caplog.at_level(logging.DEBUG):
        stt.transcribe(AUDIO, "audio/webm", "en")
    assert KEY not in caplog.text
    assert "demo.student" not in caplog.text
    assert KEY not in repr(stt)


# ---------- factory ----------

def test_factory():
    assert isinstance(create_stt_service(make_settings()), DisabledSTT)
    with pytest.raises(STTNotEnabledError):
        create_stt_service(make_settings()).transcribe(AUDIO, "audio/webm", "en")
    with pytest.raises(STTNotConfiguredError):
        create_stt_service(make_settings(stt_provider="groq_whisper")).transcribe(AUDIO, "audio/webm", "en")
    service = create_stt_service(make_settings(stt_provider="groq_whisper", groq_api_key=KEY))
    assert isinstance(service, WhisperSTT) and service.model == "whisper-large-v3"
    service.close()


# ---------- /api/stt ----------

class FakeSTT:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, []

    def transcribe(self, audio, content_type, language, context=""):
        self.calls.append((len(audio), content_type, language))
        if self.error:
            raise self.error
        return self.result


def post_audio(client, body=AUDIO, content_type="audio/webm;codecs=opus", language="en"):
    return client.post(f"/api/stt?language={language}", content=body, headers={"Content-Type": content_type})


@pytest.fixture
def whisper_app():
    return create_app(make_settings(stt_provider="groq_whisper", groq_api_key=KEY))


def test_stt_endpoint_returns_transcript(whisper_app):
    whisper_app.state.stt = FakeSTT(Transcript(text="2027 batch ke liye internship", confidence="high", language="hinglish"))
    with TestClient(whisper_app) as client:
        response = post_audio(client, language="hinglish")
    assert response.status_code == 200
    assert response.json()["text"] == "2027 batch ke liye internship"
    assert whisper_app.state.stt.calls == [(len(AUDIO), "audio/webm", "hinglish")]  # codec parameter stripped


def test_stt_endpoint_in_browser_mode_explains_itself(client):
    response = post_audio(client)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "stt_not_enabled"


def test_stt_endpoint_not_configured():
    with TestClient(create_app(make_settings(stt_provider="groq_whisper"))) as client:
        response = post_audio(client)
    assert response.status_code == 503
    assert "not set up" in response.json()["error"]["message"]


@pytest.mark.parametrize("kwargs, status, code", [
    ({"content_type": "application/json"}, 415, "unsupported_audio_type"),
    ({"body": b""}, 422, "empty_audio"),
    ({"body": b"\x00" * (MAX_AUDIO_BYTES + 1)}, 413, "audio_too_large"),
    ({"language": "fr"}, 422, "validation_error"),
])
def test_stt_endpoint_rejects_bad_requests(whisper_app, kwargs, status, code):
    whisper_app.state.stt = FakeSTT(Transcript(text="x", confidence="high", language="en"))
    with TestClient(whisper_app) as client:
        response = post_audio(client, **kwargs)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert whisper_app.state.stt.calls == []


@pytest.mark.parametrize("error, status", [(STTRateLimitError("429"), 503), (STTBadAudioError("400"), 422), (STTUnavailableError("down"), 503)])
def test_stt_endpoint_provider_errors_are_friendly(whisper_app, error, status):
    whisper_app.state.stt = FakeSTT(error=error)
    with TestClient(whisper_app) as client:
        response = post_audio(client)
    assert response.status_code == status
    assert "type your question" in response.json()["error"]["message"]


def test_health_reports_stt_status():
    with TestClient(create_app(make_settings(stt_provider="groq_whisper"))) as client:
        body = client.get("/api/health").json()
    assert body["stt"] == {"provider": "groq_whisper", "ready": False}
    assert any("GROQ_API_KEY" in w for w in body["warnings"])


# ---------- voice text uses the same chat pipeline ----------

def test_voice_message_goes_through_the_normal_agent_with_a_hint():
    app = create_app(make_settings())
    app.state.llm = llm = ScriptedLLM("Sure, here you go.", "Okay.")
    with TestClient(app) as client:
        voice = client.post("/api/chat", json={"session_id": "voice-test-0001", "message": "show AI internships for 2027", "input_mode": "voice"})
        typed = client.post("/api/chat", json={"session_id": "voice-test-0001", "message": "thanks"})
    assert voice.status_code == 200 and typed.status_code == 200
    assert "came from speech recognition" in llm.calls[0]["messages"][0].content
    assert "typed their latest message" in llm.calls[1]["messages"][0].content


def test_invalid_input_mode_rejected(client):
    response = client.post("/api/chat", json={"session_id": "voice-test-0002", "message": "hi", "input_mode": "telepathy"})
    assert response.status_code == 422


# ---------- automatic language (Mira's voice mode) ----------

def test_auto_lets_whisper_detect_the_language():
    stt, requests, _ = make_stt(lambda r: httpx.Response(200, json=verbose("मुझे प्लेसमेंट के बारे में बताओ", language="hindi")))
    result = stt.transcribe(AUDIO, "audio/webm", "auto")
    body = requests[0].content.decode("utf-8", errors="replace")
    assert 'name="language"' not in body  # nothing forced
    assert "Campus helpdesk: placements" in body  # domain words only, no language nudge
    assert len(requests) == 1
    assert (result.language, result.detected_language, result.text) == ("auto", "hindi", "मुझे प्लेसमेंट के बारे में बताओ")


def test_auto_retries_as_hindi_when_whisper_answers_in_urdu_script():
    answers = [verbose("مجھے پلیسمنٹ کے بارے میں بتاؤ", language="urdu"), verbose("मुझे प्लेसमेंट के बारे में बताओ", language="hindi")]
    stt, requests, _ = make_stt(lambda r: httpx.Response(200, json=answers.pop(0)))
    result = stt.transcribe(AUDIO, "audio/webm", "auto")
    assert len(requests) == 2
    retry = requests[1].content.decode("utf-8", errors="replace")
    assert 'name="language"\r\n\r\nhi' in retry
    assert result.text == "मुझे प्लेसमेंट के बारे में बताओ" and result.detected_language == "hindi"


def test_fixed_language_never_retries():
    stt, requests, _ = make_stt(lambda r: httpx.Response(200, json=verbose("مجھے", language="urdu")))
    stt.transcribe(AUDIO, "audio/webm", "hinglish")
    assert len(requests) == 1


def test_stt_endpoint_defaults_to_auto(whisper_app):
    whisper_app.state.stt = FakeSTT(Transcript(text="hello", confidence="high", language="auto"))
    with TestClient(whisper_app) as client:
        response = client.post("/api/stt", content=AUDIO, headers={"Content-Type": "audio/webm"})
    assert response.status_code == 200
    assert response.json()["language"] == "auto"
    assert whisper_app.state.stt.calls == [(len(AUDIO), "audio/webm", "auto")]
