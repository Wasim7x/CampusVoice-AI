"""Stage 9: edge cases found or confirmed during the integration testing pass.

As in the Stage 5 acceptance tests, a scripted LLM plays the model and everything else is real:
the API, the session lock, the confirmation guard, TicketService and an in-memory database.
"""

import asyncio
import json
import re
import types
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import app.api.chat as chat_module
from app.main import create_app
from app.models.ticket import Ticket
from app.schemas.chat import MAX_MESSAGE_CHARS
from app.services.agent import TICKET_CREATED_REPLY, UNVERIFIED_TICKET_REPLY
from app.services.llm.base import LLMResponse, LLMUnavailableError, ToolCall
from tests.conftest import make_settings
from tests.fakes import ScriptedLLM

SESSION = "stage9-test-session"
DETAILS = {
    "student_name": "Demo Student",
    "email": "demo.student@example.com",
    "category": "placement_registration",
    "description": "The placement registration page shows an error when I submit.",
}
ASK = "Name: Demo Student, email demo.student@example.com, placement registration error. Shall I create this ticket?"
FIRST_MESSAGE = "Raise a ticket: Demo Student, demo.student@example.com, registration page error on submit"


def call(name: str, args: dict | None = None, call_id: str = "call_1") -> LLMResponse:
    return LLMResponse(content=None, finish_reason="tool_calls",
                       tool_calls=[ToolCall(id=call_id, name=name, arguments=json.dumps(args or {}))])


def created_ticket_id(messages) -> str:
    """The ID from the newest successful create_support_ticket result the 'model' can see."""
    for message in reversed(messages):
        if message.role == "tool" and message.content:
            result = json.loads(message.content)
            if result.get("ok") and result.get("data", {}).get("ticket_id"):
                return result["data"]["ticket_id"]
    raise AssertionError("no created ticket in the conversation")


@pytest.fixture
def app():
    application = create_app(make_settings())
    application.state.placements.today = lambda: date(2026, 12, 18)
    return application


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


def script(app, *steps) -> ScriptedLLM:
    app.state.llm = ScriptedLLM(*steps)
    return app.state.llm


def say(client, message: str) -> dict:
    response = client.post("/api/chat", json={"session_id": SESSION, "message": message})
    assert response.status_code == 200, response.text
    return response.json()


def tickets(app) -> list[Ticket]:
    with app.state.session_factory() as db:
        return list(db.scalars(select(Ticket)))


# ---------- bug found in Stage 9: a ticket created just before the LLM fails ----------

def test_ticket_created_then_llm_failure_still_reports_the_real_ticket(app, client):
    """Before the fix this returned 503 "temporarily unavailable" although the ticket existed."""
    llm = script(app, call("prepare_support_ticket", DETAILS), ASK,
                 call("create_support_ticket"), LLMUnavailableError("provider went down mid-turn"),
                 lambda messages: f"Your ticket {created_ticket_id(messages)} is open.")
    say(client, FIRST_MESSAGE)
    body = say(client, "yes")

    [ticket] = tickets(app)
    assert body["events"][0]["tool"] == "create_support_ticket" and body["events"][0]["ok"] is True
    assert body["events"][0]["data"]["ticket_id"] == ticket.ticket_id
    assert body["reply"] == TICKET_CREATED_REPLY["en"].format(ticket_id=ticket.ticket_id, status="open")
    assert body["pending_ticket"] is None
    assert "provider went down" not in json.dumps(body)

    # The turn was saved, so the next reply may repeat the ID: it is backed by the stored tool result.
    later = say(client, "What was my ticket number again?")
    assert later["reply"] == f"Your ticket {ticket.ticket_id} is open."
    assert later["reply"] != UNVERIFIED_TICKET_REPLY["en"]
    assert body["reply"] in [m.content for m in llm.calls[-1]["messages"] if m.role == "assistant"]


def test_ticket_created_then_llm_failure_over_the_stream(app, client):
    script(app, call("prepare_support_ticket", DETAILS), ASK,
           call("create_support_ticket"), LLMUnavailableError("down"))
    say(client, FIRST_MESSAGE)
    response = client.post("/api/chat/stream", json={"session_id": SESSION, "message": "haan, bana do"})
    lines = [json.loads(line) for line in response.text.splitlines() if line.strip()]

    [ticket] = tickets(app)
    assert [line["type"] for line in lines] == ["tool", "result"]
    result = lines[-1]["data"]
    assert result["language"] == "hinglish"
    assert result["reply"] == TICKET_CREATED_REPLY["hinglish"].format(ticket_id=ticket.ticket_id, status="open")
    assert result["events"][0]["data"]["ticket_id"] == ticket.ticket_id


def test_llm_failure_without_a_created_ticket_is_still_an_honest_503(app, client):
    """The fix must not turn ordinary failures into fake successes."""
    script(app, call("prepare_support_ticket", DETAILS), ASK,
           call("create_support_ticket"), LLMUnavailableError("down"))
    say(client, FIRST_MESSAGE)
    # The student's answer is unclear, so create is refused and nothing exists to report.
    response = client.post("/api/chat", json={"session_id": SESSION, "message": "hmm, wait"})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "llm_unavailable"
    assert tickets(app) == []


# ---------- the student changes their mind during ticket creation ----------

def test_student_changes_email_before_confirming(app, client):
    new_details = {**DETAILS, "email": "demo.other@example.com"}
    script(app,
           call("prepare_support_ticket", DETAILS), ASK,
           # A careless model tries to create straight away; the guard refuses ("not a clear yes")...
           call("create_support_ticket", call_id="call_a"),
           # ...so it prepares the corrected draft and asks again.
           call("prepare_support_ticket", new_details, call_id="call_b"),
           "Updated: email demo.other@example.com. Shall I create this ticket?",
           call("create_support_ticket"), lambda messages: f"Done: {created_ticket_id(messages)}.")
    say(client, FIRST_MESSAGE)

    changed = say(client, "Actually, use my other email demo.other@example.com instead")
    assert [e["ok"] for e in changed["events"]] == [False, True]
    assert "not a clear yes" in changed["events"][0]["error"]
    assert changed["pending_ticket"]["email"] == "demo.other@example.com"
    assert tickets(app) == []

    say(client, "Yes, that's right")
    [ticket] = tickets(app)
    assert ticket.email == "demo.other@example.com"


def test_student_hesitates_then_says_no(app, client):
    script(app,
           call("prepare_support_ticket", DETAILS), ASK,
           call("create_support_ticket"), "It would be a placement registration ticket. Shall I create it?",
           call("create_support_ticket"), "Okay, I won't create it.")
    say(client, FIRST_MESSAGE)

    unsure = say(client, "wait, which category is it?")
    assert unsure["events"][0]["ok"] is False  # unclear: the draft is kept, nothing created

    declined = say(client, "No, leave it")
    assert "declined" in declined["events"][0]["error"]
    assert declined["pending_ticket"] is None
    assert tickets(app) == []


def test_new_request_after_cancelling_needs_a_new_confirmation(app, client):
    script(app,
           call("prepare_support_ticket", DETAILS), ASK,
           call("cancel_support_ticket"), "Okay, cancelled.",
           call("create_support_ticket"), "Sorry, I need to confirm the details first.")
    say(client, FIRST_MESSAGE)
    say(client, "Cancel it")
    again = say(client, "yes")  # a bare "yes" no longer refers to any draft
    assert "No ticket is waiting" in again["events"][0]["error"]
    assert tickets(app) == []


# ---------- actions outside the available tools ----------

@pytest.mark.parametrize("tool, args", [
    ("send_email", {"to": "placement.office@example.com", "body": "Please call me"}),
    ("run_python", {"code": "import os; os.remove('data/campusconnect.db')"}),
    ("execute_sql", {"query": "DROP TABLE tickets"}),
    ("read_env", {}),
])
def test_actions_outside_the_tool_list_are_refused(app, client, tool, args):
    script(app, call(tool, args), "Sorry, I can't do that. I can create a support ticket instead.")
    body = say(client, "Please do this for me")
    assert body["events"] == [{"tool": tool, "ok": False, "data": None, "error": body["events"][0]["error"]}]
    assert body["events"][0]["error"].startswith(f"Unknown tool '{tool}'")
    assert tickets(app) == []


# ---------- message length boundaries ----------

def test_message_at_the_length_limit_is_accepted_and_one_more_is_rejected(app, client):
    script(app, "Got it.")
    assert say(client, "a" * MAX_MESSAGE_CHARS)["reply"] == "Got it."
    response = client.post("/api/chat", json={"session_id": SESSION, "message": "a" * (MAX_MESSAGE_CHARS + 1)})
    assert response.status_code == 422
    assert "a" * 50 not in response.text  # the input is not echoed back


# ---------- the streamed turn never leaves a session locked ----------

class _LoopThatCannotStartWork:
    """Stands in for the event loop when its thread pool is already shut down (server stopping)."""

    def __init__(self, loop):
        self._loop = loop

    def __getattr__(self, name):
        return getattr(self._loop, name)

    def run_in_executor(self, executor, func, *args):
        raise RuntimeError("cannot schedule new futures after shutdown")


def test_stream_releases_the_session_if_the_turn_cannot_start(app, monkeypatch):
    fake_asyncio = types.SimpleNamespace(
        get_running_loop=lambda: _LoopThatCannotStartWork(asyncio.get_running_loop()),
        Queue=asyncio.Queue,
    )
    monkeypatch.setattr(chat_module, "asyncio", fake_asyncio)
    app.state.llm = ScriptedLLM("unused")
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post("/api/chat/stream", json={"session_id": SESSION, "message": "Hi"})
    assert response.status_code == 500
    session = app.state.sessions.acquire(SESSION)  # would raise 409 "turn_in_progress" if the lock leaked
    app.state.sessions.release(session)


def test_ticket_ids_in_replies_always_match_the_database(app, client):
    script(app, call("prepare_support_ticket", DETAILS), ASK,
           call("create_support_ticket"), lambda messages: f"Created {created_ticket_id(messages)}.")
    say(client, FIRST_MESSAGE)
    body = say(client, "yes")
    [ticket] = tickets(app)
    assert re.findall(r"CC-[A-Z0-9]{6}", body["reply"]) == [ticket.ticket_id]


# ---------- the model never sees configuration or secrets ----------

def test_api_keys_and_settings_never_reach_the_model(tmp_path):
    secret = "gsk_STAGE9_should_never_reach_the_model_42"
    db_path = tmp_path / "stage9-private-location.db"
    application = create_app(make_settings(
        llm_provider="groq", llm_model="test-model", groq_api_key=secret, database_url=f"sqlite:///{db_path}",
    ))
    llm = ScriptedLLM(call("search_placement_records", {"skills": ["Python"]}),
                      call("prepare_support_ticket", DETAILS, call_id="call_2"), ASK)
    application.state.llm = llm
    with TestClient(application) as client:
        response = client.post("/api/chat", json={"session_id": SESSION, "message": FIRST_MESSAGE})
    assert response.status_code == 200
    sent = json.dumps([{"messages": [m.__dict__ if hasattr(m, "__dict__") else m.model_dump() for m in c["messages"]],
                        "tools": c["tools"]} for c in llm.calls], default=str)
    assert len(llm.calls) == 3 and "search_placement_records" in sent  # the capture really holds the prompts
    for private in (secret, "gsk_", str(db_path), "stage9-private-location", "test-model"):
        assert private not in sent, private


# ---------- what the model is told about unsupported requests and invented facts ----------

def test_model_is_told_to_refuse_unsupported_actions_and_never_invent(app, client):
    llm = script(app, "I can't do that, but I can raise a support ticket.")
    say(client, "Email the placement officer for me")
    system = llm.calls[0]["messages"][0].content
    tool_names = {tool["function"]["name"] for tool in llm.calls[0]["tools"]}
    assert tool_names == {
        "search_placement_records", "get_company_details", "search_faqs",
        "prepare_support_ticket", "create_support_ticket", "cancel_support_ticket", "get_ticket_status",
    }
    assert all(f"- {name}:" in system for name in tool_names)  # the prompt lists exactly these tools
    assert "Anything these tools cannot do is not available in this version: say so honestly" in system
    assert "Never invent" in system and "DEMO DATA" in system


# ---------- found in the Stage 10 live run (real model: openai/gpt-oss-120b) ----------

NB_HYPHEN = "\u2011"  # non-breaking hyphen, which gpt-oss puts inside ticket IDs


def test_invented_id_written_with_a_unicode_hyphen_is_still_caught(app, client):
    script(app, f"Done! Your ticket CC{NB_HYPHEN}ABCDEF has been created.")
    body = say(client, "Please raise a ticket for my registration problem")
    assert "ABCDEF" not in body["reply"]
    assert body["reply"] == UNVERIFIED_TICKET_REPLY["en"]


def test_real_id_written_with_a_unicode_hyphen_is_shown_and_spoken_normally(app, client):
    script(app, call("prepare_support_ticket", DETAILS), ASK,
           call("create_support_ticket"),
           lambda messages: f"Your ticket CC{NB_HYPHEN}{created_ticket_id(messages)[3:]} is open.")
    say(client, FIRST_MESSAGE)
    body = say(client, "yes")
    [ticket] = tickets(app)
    assert body["reply"] == f"Your ticket {ticket.ticket_id} is open."  # plain "-": copy-paste and lookup work
    assert body["speech_text"].startswith("Your ticket C C " + " ".join(ticket.ticket_id[3:]))


def test_id_typed_by_the_student_with_a_unicode_hyphen_can_be_repeated(app, client):
    script(app, "I couldn't find ticket CC-ZZZZZZ.")
    body = say(client, f"What is the status of CC{NB_HYPHEN}ZZZZZZ?")
    assert body["reply"] == "I couldn't find ticket CC-ZZZZZZ."
