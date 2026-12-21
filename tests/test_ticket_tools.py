"""Ticket tools through the registry, exactly as the agent runs them (real in-memory database)."""

import json

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from app.main import create_app
from app.models.ticket import Ticket
from app.services.llm.base import ToolCall
from app.services.session_store import ConversationSession
from app.services.ticket_service import TicketService
from app.tools.registry import ToolContext
from tests.conftest import make_settings

DETAILS = {
    "student_name": "Demo Student",
    "email": "Demo.Student@Example.com",
    "category": "placement_registration",
    "description": "The placement registration page shows an error when I submit.",
}


@pytest.fixture
def app():
    application = create_app(make_settings())
    from app.database.session import init_db
    init_db(application.state.engine)
    return application


@pytest.fixture
def session():
    return ConversationSession(session_id="tool-test-session", last_active=0.0)


def run(app, session, name, args=None, *, turn, message="", raw=None):
    arguments = raw if raw is not None else json.dumps(args or {})
    context = ToolContext(session=session, user_message=message, turn=turn)
    result = app.state.tool_registry.execute(ToolCall(id="c1", name=name, arguments=arguments), context)
    return json.loads(result.to_message_content())


def ticket_count(app) -> int:
    with app.state.session_factory() as db:
        return db.scalar(select(func.count()).select_from(Ticket))


def prepare(app, session, turn=1, **overrides):
    return run(app, session, "prepare_support_ticket", {**DETAILS, **overrides}, turn=turn)


# ---------- registration and schemas ----------

def test_ticket_tools_registered_with_flat_schemas(app):
    registry = app.state.tool_registry
    assert {"prepare_support_ticket", "create_support_ticket", "cancel_support_ticket", "get_ticket_status"} <= set(registry.names())
    schemas = {s["function"]["name"]: s["function"]["parameters"] for s in registry.schemas()}
    prepare_schema = json.dumps(schemas["prepare_support_ticket"])
    assert "$ref" not in prepare_schema and "$defs" not in prepare_schema
    # Details arrive one at a time in a conversation, so none is required; the category is the
    # student's words or an internal name, mapped in code (services/ticket_fields.py).
    assert not schemas["prepare_support_ticket"].get("required")
    category = schemas["prepare_support_ticket"]["properties"]["category"]
    assert category["type"] == "string"
    for name in ("placement_registration", "eligibility", "documents", "technical", "other"):
        assert name in category["description"]
    assert schemas["create_support_ticket"]["properties"] == {}  # takes no details: uses the confirmed draft


def test_prompt_contains_ticket_rules(app):
    text = app.state.tool_registry.capability_text()
    assert "Would you like me to create this support ticket?" in text
    assert "Never make up a ticket ID" in text


# ---------- prepare ----------

def test_prepare_validates_and_stores_draft_without_creating(app, session):
    body = prepare(app, session)
    assert body["ok"] is True
    data = body["data"]
    assert data["ticket_created"] is False
    assert data["status"] == "awaiting_confirmation"
    assert data["summary"]["email"] == "demo.student@example.com"  # normalized by the same model as the API
    assert session.pending_ticket.prepared_turn == 1
    assert ticket_count(app) == 0


@pytest.mark.parametrize("override, message", [
    ({"email": "not-an-email"}, "Please enter a valid email address"),
    ({"description": "short"}, "at least 10 characters"),
    ({"student_name": "12345"}, "Name must contain letters"),
    ({"category": "hostel"}, "category"),
    ({"status": "resolved"}, "Extra inputs"),  # the model cannot set fields the API doesn't allow
])
def test_prepare_rejects_invalid_details(app, session, override, message):
    body = prepare(app, session, **override)
    assert body["ok"] is False
    assert message in body["error"]
    assert session.pending_ticket is None


def test_prepare_applies_allowed_email_domains(session):
    app = create_app(make_settings(allowed_email_domains="college.edu"))
    body = prepare(app, session)
    assert body["ok"] is False
    assert "college email" in body["error"]
    assert session.pending_ticket is None
    assert prepare(app, session, email="demo@college.edu")["ok"] is True


# ---------- create: the confirmation guard ----------

def test_create_after_yes_in_next_turn_creates_real_ticket(app, session):
    prepare(app, session, turn=1)
    body = run(app, session, "create_support_ticket", turn=2, message="Yes, create the ticket")
    assert body["ok"] is True
    data = body["data"]
    assert data["ticket_created"] is True and data["duplicate"] is False
    assert data["status"] == "open"
    assert data["email_masked"] == "de***@example.com"
    assert data["notice"] == "This is an application-level demo ticket, stored in CampusConnect."
    # Gmail isn't set up in tests: the ticket is created, and the email note says so (pass 6, Stage 3).
    # The model gets the note in words; the status codes are only in the page's copy.
    assert data["email_note"].startswith("No confirmation email was sent")
    assert "user_email_status" not in data and "admin_email_status" not in data
    assert session.pending_ticket is None

    with app.state.session_factory() as db:
        stored = TicketService(db).get(data["ticket_id"])  # the returned ID really exists
        assert stored.channel == "agent"
        assert stored.description == DETAILS["description"]


def test_create_without_draft_is_refused(app, session):
    body = run(app, session, "create_support_ticket", turn=1, message="yes")
    assert body["ok"] is False
    assert "NO ticket was created" in body["error"]
    assert ticket_count(app) == 0


def test_create_in_the_same_turn_as_prepare_is_refused(app, session):
    prepare(app, session, turn=3)
    body = run(app, session, "create_support_ticket", turn=3, message="Raise a ticket, yes I confirm")
    assert body["ok"] is False
    assert "has not seen the summary" in body["error"]
    assert ticket_count(app) == 0
    assert session.pending_ticket is not None  # still waiting for the real answer


def test_create_after_no_is_refused_and_withdraws_the_question(app, session):
    prepare(app, session, turn=1)
    body = run(app, session, "create_support_ticket", turn=2, message="No, cancel it")
    assert body["ok"] is False
    assert "declined" in body["error"]
    assert session.pending_ticket is None  # nothing is waiting for a yes any more...
    assert ticket_count(app) == 0
    # ...but the details stay, so the student can fix one or come back later without repeating them.
    assert session.ticket_draft.saved()["student_name"] == DETAILS["student_name"]
    assert run(app, session, "create_support_ticket", turn=3, message="yes")["ok"] is False
    assert ticket_count(app) == 0


def test_create_after_unclear_reply_keeps_draft_for_another_answer(app, session):
    prepare(app, session, turn=1)
    body = run(app, session, "create_support_ticket", turn=2, message="what category did you pick?")
    assert body["ok"] is False
    assert "not a clear yes" in body["error"]
    assert session.pending_ticket.prepared_turn == 2
    assert run(app, session, "create_support_ticket", turn=3, message="ok")["ok"] is True
    assert ticket_count(app) == 1


def test_create_cannot_change_details(app, session):
    prepare(app, session, turn=1)
    body = run(app, session, "create_support_ticket", {"email": "someone.else@example.com"}, turn=2, message="yes")
    assert body["ok"] is False
    assert "Extra inputs" in body["error"]
    assert ticket_count(app) == 0


def test_create_accepts_null_arguments(app, session):
    prepare(app, session, turn=1)
    assert run(app, session, "create_support_ticket", turn=2, message="yes", raw="null")["ok"] is True


def test_stale_draft_expires(app, session):
    prepare(app, session, turn=1)
    session.expire_pending(3)  # the agent does this at the start of turn 3
    assert session.pending_ticket is None
    assert run(app, session, "create_support_ticket", turn=3, message="yes")["ok"] is False


def test_repeated_create_returns_duplicate_not_a_second_ticket(app, session):
    prepare(app, session, turn=1)
    first = run(app, session, "create_support_ticket", turn=2, message="yes")["data"]
    prepare(app, session, turn=3)
    second = run(app, session, "create_support_ticket", turn=4, message="yes")["data"]
    assert second["duplicate"] is True and second["ticket_created"] is False
    assert second["ticket_id"] == first["ticket_id"]
    assert ticket_count(app) == 1


# ---------- failures ----------

def test_database_failure_is_reported_and_draft_kept_for_retry(app, session, monkeypatch):
    prepare(app, session, turn=1)

    def broken_insert(self, data, channel):
        raise OperationalError("INSERT", {}, Exception("disk I/O error"))

    with monkeypatch.context() as patch:
        patch.setattr(TicketService, "_insert_with_unique_id", broken_insert)
        body = run(app, session, "create_support_ticket", turn=2, message="yes")
    assert body["ok"] is False
    assert body["error"].startswith("The ticket was NOT created: We couldn't save your ticket")
    assert "disk I/O" not in body["error"]  # internal details stay in the server log
    assert session.pending_ticket is not None
    assert ticket_count(app) == 0

    retry = run(app, session, "create_support_ticket", turn=3, message="yes, try again")
    assert retry["ok"] is False  # "try again" is not on the confirmation list: ask for a plain yes
    assert run(app, session, "create_support_ticket", turn=4, message="yes")["ok"] is True
    assert ticket_count(app) == 1


def test_unexpected_error_gives_generic_message(app, session, monkeypatch):
    prepare(app, session, turn=1)
    monkeypatch.setattr(TicketService, "create", lambda *a, **k: 1 / 0)
    body = run(app, session, "create_support_ticket", turn=2, message="yes")
    assert body == {"ok": False, "error": "The tool failed unexpectedly, so the action was not completed."}


# ---------- cancel ----------

def test_cancel(app, session):
    prepare(app, session, turn=1)
    body = run(app, session, "cancel_support_ticket", turn=2, message="no")
    assert body["data"] == {"cancelled": True, "ticket_created": False}
    assert session.pending_ticket is None
    again = run(app, session, "cancel_support_ticket", turn=3, message="no")
    assert again["data"]["cancelled"] is False


# ---------- status ----------

def test_status_lookup(app, session):
    prepare(app, session, turn=1)
    ticket_id = run(app, session, "create_support_ticket", turn=2, message="yes")["data"]["ticket_id"]

    body = run(app, session, "get_ticket_status", {"ticket_id": ticket_id.lower().replace("-", " ")}, turn=3)
    assert body["ok"] is True
    ticket = body["data"]["ticket"]
    assert ticket["ticket_id"] == ticket_id
    assert ticket["status"] == "open"
    assert ticket["email_masked"] == "de***@example.com"
    assert "student_name" not in ticket and "email" not in ticket


@pytest.mark.parametrize("ticket_id, message", [
    ("CC-ZZZZZZ", "No ticket found with ID CC-ZZZZZZ"),
    ("hello", "doesn't look like a ticket ID"),
])
def test_status_lookup_errors(app, session, ticket_id, message):
    body = run(app, session, "get_ticket_status", {"ticket_id": ticket_id}, turn=1)
    assert body["ok"] is False
    assert message in body["error"]
