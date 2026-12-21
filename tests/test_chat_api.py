"""/api/chat with the real agent pipeline and a scripted LLM injected into the app."""

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.main import create_app
from app.services.llm.base import (
    LLMAuthError,
    LLMBadResponseError,
    LLMConfigError,
    LLMRateLimitError,
    LLMResponse,
    LLMUnavailableError,
    ToolCall,
)
from app.tools.registry import Tool
from tests.conftest import make_settings
from tests.fakes import ScriptedLLM

SESSION = "chat-session-0001"
KEY = "gsk_TEST_KEY_must_never_leak_42"


@pytest.fixture
def app():
    return create_app(make_settings())


def send(client, message, session=SESSION):
    return client.post("/api/chat", json={"session_id": session, "message": message})


def test_agent_reply_with_language(app):
    app.state.llm = ScriptedLLM("Haan, main madad kar sakta hoon.")
    with TestClient(app) as client:
        body = send(client, "Mujhe placement ke baare mein jaankari chahiye").json()
    assert body == {
        "session_id": SESSION, "reply": "Haan, main madad kar sakta hoon.",
        "source": "agent", "language": "hinglish", "language_reason": "words",
        "speech_text": "Haan, main madad kar sakta hoon.",
        "events": [], "pending_ticket": None, "expects": None, "ticket_choice": None, "ticket_form": None,
    }


def test_context_is_kept_per_session(app):
    llm = ScriptedLLM("Which company?", "Noted.", "Hello!")
    app.state.llm = llm
    with TestClient(app) as client:
        send(client, "What is the CGPA cut-off?")
        send(client, "Demo Company")
        send(client, "Hi", session="another-session-0002")
    assert [m.content for m in llm.calls[1]["messages"][1:]] == ["What is the CGPA cut-off?", "Which company?", "Demo Company"]
    assert llm.roles(2) == ["system", "user"]  # a different session sees no earlier history


@pytest.mark.parametrize(
    "error",
    [LLMAuthError("groq: HTTP 401"), LLMConfigError("groq: HTTP 404"), LLMRateLimitError("groq: HTTP 429"),
     LLMUnavailableError("groq: request timed out"), LLMBadResponseError("groq: HTTP 400")],
)
def test_provider_failures_become_friendly_503s(app, error):
    app.state.llm = ScriptedLLM(error)
    with TestClient(app) as client:
        response = send(client, "Hello")
    assert response.status_code == 503
    assert response.json() == {"error": {"code": error.code, "message": error.user_message}}
    assert "HTTP" not in response.text  # technical detail stays in the server log


def test_failed_turn_is_not_saved_and_retry_works(app):
    llm = ScriptedLLM(LLMUnavailableError("down"), "Back online!")
    app.state.llm = llm
    with TestClient(app) as client:
        assert send(client, "Hello").status_code == 503
        assert send(client, "Hello again").json()["reply"] == "Back online!"
    assert [m.content for m in llm.calls[1]["messages"][1:]] == ["Hello again"]


def test_missing_api_key_reports_not_configured_without_leaking_anything():
    settings = make_settings(llm_provider="groq", llm_model="")
    with TestClient(create_app(settings)) as client:
        response = send(client, "Hello")
        health = client.get("/api/health").json()
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "llm_not_configured"
    assert health["llm"]["ready"] is False
    assert any("GROQ_API_KEY" in w for w in health["warnings"])


def test_configured_key_never_appears_in_chat_errors():
    settings = make_settings(llm_provider="groq", llm_model="m", groq_api_key=KEY, llm_base_url="http://127.0.0.1:9/v1", llm_timeout_seconds=0.5)
    app = create_app(settings)
    app.state.llm._sleep = lambda s: None  # skip the retry wait
    with TestClient(app) as client:
        response = send(client, "Hello")  # nothing listens on port 9 -> network error
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "llm_unavailable"
    assert KEY not in response.text


def test_clear_session_forgets_history(app):
    llm = ScriptedLLM("One", "Two")
    app.state.llm = llm
    with TestClient(app) as client:
        send(client, "First")
        assert client.delete(f"/api/chat/sessions/{SESSION}").status_code == 204
        assert client.delete(f"/api/chat/sessions/{SESSION}").status_code == 204  # idempotent
        send(client, "Second")
        assert client.delete("/api/chat/sessions/bad id!").status_code in (404, 422)
    assert llm.roles(1) == ["system", "user"]


def test_overlapping_turn_on_same_session_gets_409(app):
    app.state.llm = ScriptedLLM("unused")
    with TestClient(app) as client:
        session = app.state.sessions.get_or_create(SESSION)
        session.lock.acquire()  # simulate a turn that is still running
        try:
            response = send(client, "Are you there?")
        finally:
            session.lock.release()
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "turn_in_progress"


def test_tool_events_are_returned(app):
    class NoArgs(BaseModel):
        pass

    app.state.tool_registry.register(
        Tool(name="ping", description="Ping.", args_model=NoArgs, handler=lambda a, c: {"pong": True})
    )
    app.state.llm = ScriptedLLM(LLMResponse(content=None, tool_calls=[ToolCall("c1", "ping", "{}")]), "Pong received.")
    with TestClient(app) as client:
        body = send(client, "ping").json()
    assert body["events"] == [{"tool": "ping", "ok": True, "data": {"pong": True}, "error": None}]
    assert body["reply"] == "Pong received."
