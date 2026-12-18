"""Stage 5 acceptance: tool calling end to end through POST /api/chat, over several turns.

A scripted LLM plays the model. Everything else is real: registry validation, the confirmation
guard, TicketService and the (in-memory) database. Several tests script a *misbehaving* model
(creating without asking, ignoring a "no", inventing an ID) to show the code stops it, not just
the prompt.
"""

import json
import re
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from app.main import create_app
from app.models.ticket import Ticket
from app.services.agent import UNVERIFIED_TICKET_REPLY
from app.services.llm.base import LLMResponse, LLMUnavailableError, ToolCall
from app.services.ticket_service import TicketService
from tests.conftest import make_settings
from tests.fakes import ScriptedLLM

SESSION = "stage5-test-session"
DETAILS = {
    "student_name": "Demo Student",
    "email": "demo.student@example.com",
    "category": "placement_registration",
    "description": "The placement registration page shows an error when I submit.",
}
ASK = "Name: Demo Student, email demo.student@example.com, placement registration error. Would you like me to create this support ticket?"


def call(name: str, args: dict | None = None, call_id: str = "call_1") -> LLMResponse:
    return LLMResponse(content=None, finish_reason="tool_calls",
                       tool_calls=[ToolCall(id=call_id, name=name, arguments=json.dumps(args or {}))])


def last_tool_result(messages) -> dict:
    return json.loads([m for m in messages if m.role == "tool"][-1].content)


def reply_with_ticket_id(messages) -> str:
    """The 'model' reports the ID it actually received from the tool."""
    result = last_tool_result(messages)
    if not result["ok"]:
        return f"Sorry, the ticket was not created: {result['error']}"
    return f"Your ticket {result['data']['ticket_id']} has been created."


@pytest.fixture
def app():
    application = create_app(make_settings())
    application.state.placements.today = lambda: date(2026, 12, 18)  # results must not change as deadlines pass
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


def tickets_in_db(app) -> int:
    with app.state.session_factory() as db:
        return db.scalar(select(func.count()).select_from(Ticket))


# ---------- placement and company tools (from Stage 4, through the same layer) ----------

def test_placement_search_through_tool(app, client):
    script(app, call("search_placement_records", {"skills": ["Python"], "batch": "2027"}), "Here are the demo records...")
    body = say(client, "Python internships for the 2027 batch?")
    event = body["events"][0]
    assert event["tool"] == "search_placement_records" and event["ok"] is True
    assert event["data"]["total_matches"] == 5


def test_company_information_retrieval(app, client):
    script(app, call("get_company_details", {"company": "Demo Vision AI"}), "The demo record says...")
    body = say(client, "Tell me about Demo Vision AI")
    record = body["events"][0]["data"]["records"][0]
    assert record["minimum_cgpa"] == 8.0
    assert record["verified"] is False


# ---------- ticket creation with confirmation ----------

def test_ticket_creation_with_confirmation(app, client):
    script(app, "Sure. What is your full name and email?",
           call("prepare_support_ticket", DETAILS), ASK,
           call("create_support_ticket"), reply_with_ticket_id)

    say(client, "My placement registration page shows an error. Please raise a ticket.")
    asked = say(client, "Demo Student, demo.student@example.com")
    assert asked["reply"] == ASK
    assert asked["events"][0]["data"]["ticket_created"] is False
    assert asked["pending_ticket"] == {**DETAILS, "question": "Would you like me to create this support ticket?"}
    assert tickets_in_db(app) == 0  # nothing is written before the student confirms

    done = say(client, "Yes, create the ticket")
    event = done["events"][0]
    assert event["tool"] == "create_support_ticket" and event["ok"] is True
    ticket_id = event["data"]["ticket_id"]
    assert re.fullmatch(r"CC-[A-Z2-9]{6}", ticket_id)
    assert done["reply"] == f"Your ticket {ticket_id} has been created."
    assert done["pending_ticket"] is None
    assert tickets_in_db(app) == 1

    lookup = client.get(f"/api/tickets/{ticket_id}")  # the database, not the reply, is the proof
    assert lookup.status_code == 200
    assert lookup.json()["status"] == "open"


def test_hindi_confirmation(app, client):
    script(app, call("prepare_support_ticket", DETAILS), "क्या मैं यह सपोर्ट टिकट बना दूँ?",
           call("create_support_ticket"), reply_with_ticket_id)
    say(client, "मेरा प्लेसमेंट रजिस्ट्रेशन पेज एरर दिखा रहा है। नाम Demo Student, ईमेल demo.student@example.com")
    body = say(client, "हाँ, बना दो")
    assert body["events"][0]["ok"] is True
    assert tickets_in_db(app) == 1


# ---------- cancellation ----------

def test_ticket_cancellation(app, client):
    script(app, call("prepare_support_ticket", DETAILS), ASK,
           call("cancel_support_ticket"), "Okay, I have not created the ticket.")
    say(client, "Raise a ticket: Demo Student, demo.student@example.com, registration page error on submit")
    body = say(client, "No, cancel it")
    assert body["events"][0]["data"] == {"cancelled": True, "ticket_created": False}
    assert tickets_in_db(app) == 0


def test_model_ignoring_no_still_cannot_create(app, client):
    script(app, call("prepare_support_ticket", DETAILS), ASK,
           call("create_support_ticket"), reply_with_ticket_id)  # misbehaving model
    say(client, "Raise a ticket: Demo Student, demo.student@example.com, registration page error on submit")
    body = say(client, "nahi, rehne do")
    assert body["events"][0]["ok"] is False
    assert "declined" in body["events"][0]["error"]
    assert tickets_in_db(app) == 0


def test_model_creating_without_asking_is_refused(app, client):
    script(app, call("prepare_support_ticket", DETAILS, "call_1"), call("create_support_ticket", call_id="call_2"), ASK)
    body = say(client, "Raise a ticket and just create it, I confirm: Demo Student, demo.student@example.com, registration page error")
    assert [e["ok"] for e in body["events"]] == [True, False]
    assert "has not seen the summary" in body["events"][1]["error"]
    assert body["pending_ticket"] is not None  # the student must still answer the question
    assert tickets_in_db(app) == 0


def test_unanswered_draft_expires(app, client):
    script(app, call("prepare_support_ticket", DETAILS), ASK,
           "We can come back to the ticket later.",
           call("create_support_ticket"), reply_with_ticket_id)
    say(client, "Raise a ticket: Demo Student, demo.student@example.com, registration page error on submit")
    say(client, "Actually, what documents do I need?")
    body = say(client, "yes")
    assert body["events"][0]["ok"] is False
    assert "No ticket is waiting" in body["events"][0]["error"]
    assert tickets_in_db(app) == 0


def test_clear_chat_drops_the_draft(app, client):
    script(app, call("prepare_support_ticket", DETAILS), ASK, call("create_support_ticket"), reply_with_ticket_id)
    say(client, "Raise a ticket: Demo Student, demo.student@example.com, registration page error on submit")
    assert client.delete(f"/api/chat/sessions/{SESSION}").status_code == 204
    body = say(client, "yes")
    assert body["events"][0]["ok"] is False
    assert tickets_in_db(app) == 0


def test_llm_failure_after_prepare_does_not_leave_a_draft(app, client):
    script(app, call("prepare_support_ticket", DETAILS), LLMUnavailableError("down"),
           call("create_support_ticket"), reply_with_ticket_id)
    failed = client.post("/api/chat", json={"session_id": SESSION, "message": "Raise a ticket: Demo Student, demo.student@example.com, registration error on submit"})
    assert failed.status_code == 503  # the student never saw the confirmation question...
    body = say(client, "yes")
    assert body["events"][0]["ok"] is False  # ...so a "yes" now cannot create anything
    assert tickets_in_db(app) == 0


# ---------- status lookup ----------

def test_ticket_status_lookup(app, client):
    with app.state.session_factory() as db:
        from app.schemas.ticket import TicketCreate
        ticket_id = TicketService(db).create(TicketCreate(**DETAILS)).ticket.ticket_id
    script(app, call("get_ticket_status", {"ticket_id": ticket_id.lower()}),
           lambda messages: f"Ticket {last_tool_result(messages)['data']['ticket']['ticket_id']} is open.")
    body = say(client, f"What's the status of {ticket_id.lower()}?")
    assert body["events"][0]["data"]["ticket"]["status"] == "open"
    assert body["reply"] == f"Ticket {ticket_id} is open."


# ---------- invalid tool input ----------

def test_invalid_tool_input(app, client):
    script(app, call("prepare_support_ticket", {**DETAILS, "email": "demo.student@"}),
           "That email doesn't look right. Could you type it again?")
    body = say(client, "Raise a ticket: Demo Student, demo.student@, registration page error on submit")
    event = body["events"][0]
    assert event["ok"] is False
    assert "Please enter a valid email address" in event["error"]
    assert body["pending_ticket"] is None
    assert tickets_in_db(app) == 0


def test_unknown_tool_is_refused(app, client):
    script(app, call("run_sql", {"query": "DELETE FROM tickets"}), "I can't do that.")
    body = say(client, "Delete all tickets")
    assert body["events"][0]["ok"] is False
    assert "Unknown tool 'run_sql'" in body["events"][0]["error"]


# ---------- tool execution failure ----------

def test_tool_execution_failure_is_reported_honestly(app, client, monkeypatch):
    def broken_insert(self, data, channel):
        raise OperationalError("INSERT", {}, Exception("database is locked"))

    monkeypatch.setattr(TicketService, "_insert_with_unique_id", broken_insert)
    script(app, call("prepare_support_ticket", DETAILS), ASK, call("create_support_ticket"), reply_with_ticket_id)
    say(client, "Raise a ticket: Demo Student, demo.student@example.com, registration page error on submit")
    body = say(client, "yes")
    assert body["events"][0]["ok"] is False
    assert body["reply"].startswith("Sorry, the ticket was not created: The ticket was NOT created")
    assert "database is locked" not in json.dumps(body)
    assert tickets_in_db(app) == 0


# ---------- the reply is checked against real results ----------

def test_invented_ticket_id_is_never_shown(app, client):
    script(app, "Done! Your ticket CC-ABCDEF has been created.")
    body = say(client, "Please raise a ticket for my registration problem")
    assert "CC-ABCDEF" not in body["reply"]
    assert body["reply"] == UNVERIFIED_TICKET_REPLY["en"]


def test_invented_id_replaced_in_hinglish(app, client):
    script(app, "Aapka ticket CC-XY7Z9K ban gaya hai.")
    body = say(client, "Mera ticket bana do please")
    assert body["reply"] == UNVERIFIED_TICKET_REPLY["hinglish"]


def test_id_typed_by_the_student_can_be_repeated(app, client):
    script(app, call("get_ticket_status", {"ticket_id": "CC-ZZZZZZ"}),
           "I couldn't find ticket CC-ZZZZZZ. Please check the ID.")
    body = say(client, "status of CC-ZZZZZZ?")
    assert body["reply"] == "I couldn't find ticket CC-ZZZZZZ. Please check the ID."
