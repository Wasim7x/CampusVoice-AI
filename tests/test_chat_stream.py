"""Stage 8: POST /api/chat/stream reports each tool as it starts, then the same result as POST /api/chat."""

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.llm.base import LLMResponse, LLMUnavailableError, ToolCall
from tests.conftest import make_settings
from tests.fakes import ScriptedLLM

SESSION = "stream-test-session"


def call(*names: str) -> LLMResponse:
    return LLMResponse(
        content=None,
        finish_reason="tool_calls",
        tool_calls=[ToolCall(id=f"call_{i}", name=n, arguments=json.dumps(ARGS.get(n, {}))) for i, n in enumerate(names)],
    )


ARGS = {
    "search_placement_records": {"role_keywords": "AI", "job_type": "internship", "batch": 2027},
    "search_faqs": {"query": "documents"},
}


@pytest.fixture
def app():
    application = create_app(make_settings())
    application.state.placements.today = lambda: date(2026, 12, 18)
    return application


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


def stream(client, message, session=SESSION):
    response = client.post("/api/chat/stream", json={"session_id": session, "message": message})
    lines = [json.loads(line) for line in response.text.splitlines() if line.strip()]
    return response, lines


def test_plain_reply_is_a_single_result_line(app, client):
    app.state.llm = ScriptedLLM("Hello! How can I help?")
    response, lines = stream(client, "Hi")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert lines == [{
        "type": "result",
        "data": {
            "session_id": SESSION, "reply": "Hello! How can I help?", "source": "agent", "language": "en",
            "language_reason": "default",  # "Hi" shows no language and there is no conversation yet
            "speech_text": "Hello! How can I help?", "events": [], "pending_ticket": None, "expects": None,
            "ticket_choice": None, "ticket_form": None,
        },
    }]


def test_each_tool_is_announced_before_the_result(app, client):
    app.state.llm = ScriptedLLM(
        call("search_placement_records"),
        call("search_faqs"),
        "Demo Language AI has an AI internship for the 2027 batch (demo data).",
    )
    _, lines = stream(client, "AI internships for 2027 and documents needed?")
    assert [line["type"] for line in lines] == ["tool", "tool", "result"]
    assert [line["tool"] for line in lines[:2]] == ["search_placement_records", "search_faqs"]
    result = lines[-1]["data"]
    assert [e["tool"] for e in result["events"]] == ["search_placement_records", "search_faqs"]
    assert result["events"][0]["ok"] and result["events"][0]["data"]["records"]


def test_stream_and_plain_endpoint_give_the_same_result(app, client):
    app.state.llm = ScriptedLLM(call("search_placement_records"), "One internship (demo data).")
    _, lines = stream(client, "AI internships for 2027?")
    app.state.llm = ScriptedLLM(call("search_placement_records"), "One internship (demo data).")
    plain = client.post("/api/chat", json={"session_id": "other-session-01", "message": "AI internships for 2027?"}).json()
    streamed = lines[-1]["data"]
    assert {**streamed, "session_id": None} == {**plain, "session_id": None}


def test_provider_failure_becomes_an_error_line_and_frees_the_session(app, client):
    app.state.llm = ScriptedLLM(LLMUnavailableError("upstream 503 with internal detail"))
    response, lines = stream(client, "Hi")
    assert response.status_code == 200  # the status was sent before the failure happened
    assert lines == [{"type": "error", "error": {
        "code": "llm_unavailable",
        "message": "The AI assistant is temporarily unavailable. Please try again in a moment.",
    }}]
    assert "internal detail" not in response.text

    app.state.llm = ScriptedLLM("Back again.")
    _, lines = stream(client, "Hi again")
    assert lines[-1]["data"]["reply"] == "Back again."


def test_unexpected_error_is_generic_and_frees_the_session(app, client, caplog):
    app.state.llm = ScriptedLLM(RuntimeError("secret stack detail"))
    response, lines = stream(client, "Hi")
    assert lines == [{"type": "error", "error": {
        "code": "internal_error", "message": "Something went wrong on our side. Please try again.",
    }}]
    assert "secret" not in response.text
    assert "Unhandled error in a streamed chat turn" in caplog.text  # full detail stays in the server log

    app.state.llm = ScriptedLLM("Fine now.")
    assert stream(client, "Hi")[1][-1]["data"]["reply"] == "Fine now."


def test_busy_session_is_refused_with_409_before_streaming(app, client):
    app.state.llm = ScriptedLLM("unused")
    session = app.state.sessions.acquire(SESSION)  # a turn is already running for this session
    try:
        response = client.post("/api/chat/stream", json={"session_id": SESSION, "message": "Hi"})
    finally:
        app.state.sessions.release(session)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "turn_in_progress"


def test_invalid_request_is_a_normal_422(client):
    response = client.post("/api/chat/stream", json={"session_id": SESSION, "message": "   "})
    assert response.status_code == 422
    assert response.json()["error"]["message"] == "Message cannot be empty."


def test_hindi_is_sent_as_readable_utf8(app, client):
    app.state.llm = ScriptedLLM("नमस्ते! मैं आपकी कैसे मदद कर सकता हूँ?")
    response, lines = stream(client, "नमस्ते, मुझे मदद चाहिए")
    assert "नमस्ते" in response.text  # not \\u escapes
    assert lines[-1]["data"]["language"] == "hi"


def test_conversation_memory_works_across_streamed_turns(app, client):
    llm = ScriptedLLM("Which company?", "Noted.")
    app.state.llm = llm
    stream(client, "What is the CGPA cut-off?")
    stream(client, "Demo Company")
    assert [m.content for m in llm.calls[1]["messages"] if m.role == "user"] == ["What is the CGPA cut-off?", "Demo Company"]


def test_a_wait_for_the_ai_service_is_reported_before_the_answer(app, client):
    # The provider calls notify_wait() before it sleeps on a 429 (see test_llm_provider.py). The page
    # gets a "wait" line, so it can say "waiting about 20 s" instead of looking frozen.
    from app.services.llm.base import notify_wait

    def slow_reply(messages):
        notify_wait(19.6)
        return "Here you go."

    app.state.llm = ScriptedLLM(slow_reply)
    _, lines = stream(client, "Hello")
    assert lines[0] == {"type": "wait", "seconds": 20}
    assert lines[-1]["type"] == "result" and lines[-1]["data"]["reply"] == "Here you go."


def test_a_rate_limit_error_tells_the_student_when_to_try_again(app, client):
    from app.services.llm.base import LLMRateLimitError

    app.state.llm = ScriptedLLM(LLMRateLimitError("groq: HTTP 429", retry_after=50))
    _, lines = stream(client, "Hello")
    assert lines[-1]["type"] == "error"
    assert lines[-1]["error"]["code"] == "llm_rate_limited"
    assert "try again in about 50 seconds" in lines[-1]["error"]["message"]
