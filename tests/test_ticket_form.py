"""Pass 6, Stage 2: the ticket form next to the spoken ticket flow, and read-backs of heard details.

What is guaranteed (a scripted LLM plays the model; tools, sessions, the database and the API are real):
  1. Asked for a ticket with no details yet, Mira offers two ways: the form, or answering here.
     The reply carries `ticket_choice` (the page shows both as buttons) and expects "method".
     Details given with the request are kept (they fill in the form), and only the student's
     answer to that question starts the questions: the model can't skip it by passing
     method="conversation" itself. Regression tests for the two live conversations of 2026-12-21.
  2. Choosing the form (by saying so, or the model passing method="form") returns `ticket_form`,
     filled in with anything already saved. Nothing is created until the form is submitted.
  3. The form submits to the existing POST /api/tickets, so it uses the same TicketService, rules,
     duplicate protection and response as every other ticket. With `session_id` it is stored with
     channel "form", the conversation's draft is finished, and Mira knows the new ticket's ID.
  4. Cancelling the form discards the draft (DELETE .../ticket-draft), like cancel_support_ticket.
  5. A name or email heard by speech recognition is read back before going on; the student's
     yes / no is checked in code. Typed details are not read back.
"""

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import create_app
from app.models.ticket import Ticket
from app.services.agent import ticket_note
from app.services.confirmation import classify_readback
from app.services.llm.base import LLMResponse, LLMUnavailableError, ToolCall
from app.services.session_store import TicketDraft
from app.services.speech_text import to_speech_text
from app.services.ticket_fields import match_method
from tests.conftest import make_settings
from tests.fakes import ScriptedLLM

SESSION = "ticket-form-session-01"
FORM = {
    "student_name": "Priya Sharma",
    "email": "Priya.Sharma@Example.com",
    "category": "documents",
    "description": "My marksheet upload keeps failing on the portal.",
}


def call(name, **args):
    return LLMResponse(content=None, finish_reason="tool_calls",
                       tool_calls=[ToolCall(id=f"call_{name}", name=name, arguments=json.dumps(args))])


@pytest.fixture
def app():
    from app.database.session import init_db

    application = create_app(make_settings())
    init_db(application.state.engine)
    application.state.placements.today = lambda: date(2026, 12, 21)
    return application


@pytest.fixture
def client(app):
    """Open for the whole test: the in-memory database lives as long as the app is running."""
    with TestClient(app) as test_client:
        yield test_client


def say(client, message, input_mode="text", session=SESSION):
    response = client.post("/api/chat", json={"session_id": session, "message": message, "input_mode": input_mode})
    assert response.status_code == 200, response.text
    return response.json()


def submit_form(client, session=SESSION, **changes):
    params = {"session_id": session} if session else {}
    return client.post("/api/tickets", params=params, json={**FORM, **changes})


def stored_tickets(app):
    with app.state.session_factory() as db:
        return db.scalars(select(Ticket)).all()


def draft_of(app, session=SESSION):
    return app.state.sessions.get_or_create(session).ticket_draft


def last_tool_result(llm, call_index):
    """The tool result the model was shown in a call (the last tool message before it)."""
    tool_messages = [m for m in llm.calls[call_index]["messages"] if m.role == "tool"]
    return json.loads(tool_messages[-1].content)


# ---------- 1. the two ways are offered ----------

def test_a_ticket_request_without_details_offers_the_form_or_answering_here(app, client):
    llm = ScriptedLLM(call("prepare_support_ticket"), "Sure! Would you like to fill out a form, or answer a few questions here?")
    app.state.llm = llm
    reply = say(client, "I want to raise a ticket")
    result = reply["events"][0]["data"]
    assert result["status"] == "choose_method" and result["ticket_created"] is False
    assert "fill out a form, or answer a few questions here in chat" in result["next_step"]
    assert reply["expects"] == "method"
    assert reply["ticket_choice"] == {"student_name": None, "email": None, "category": None, "description": None}
    assert reply["ticket_form"] is None
    assert stored_tickets(app) == []


def test_in_voice_mode_the_choice_is_form_or_speaking(app, client):
    llm = ScriptedLLM(call("prepare_support_ticket"), "Would you like a form, or to tell me by speaking?")
    app.state.llm = llm
    reply = say(client, "Can you raise a ticket?", input_mode="voice")
    assert "fill out a form on the screen, or tell you the details by speaking" in reply["events"][0]["data"]["next_step"]


def test_details_given_with_the_request_are_kept_and_the_choice_is_still_offered(app, client):
    """Giving a detail is not choosing to answer here: the name is kept and fills in the form if chosen."""
    llm = ScriptedLLM(call("prepare_support_ticket", student_name="Priya Sharma"), "Form, or here in chat?")
    app.state.llm = llm
    reply = say(client, "Raise a ticket, my name is Priya Sharma")
    assert reply["events"][0]["data"]["status"] == "choose_method"
    assert reply["ticket_choice"]["student_name"] == "Priya Sharma" and reply["expects"] == "method"
    assert draft_of(app).method is None


def test_a_request_with_every_detail_goes_straight_to_the_summary(app, client):
    """Nothing is left to fill in, so there is nothing to choose: the summary is read back."""
    llm = ScriptedLLM(call("prepare_support_ticket", **FORM), "Here's the summary. Would you like me to create this support ticket?")
    app.state.llm = llm
    reply = say(client, "Raise a ticket: Priya Sharma, Priya.Sharma@Example.com, documents, my marksheet upload keeps failing.")
    assert reply["events"][0]["data"]["status"] == "awaiting_confirmation"
    assert reply["expects"] == "confirmation" and reply["ticket_choice"] is None


# The two live conversations of 2026-12-21 (voice): what the model actually did, replayed.

def test_live_1_a_ticket_request_offers_the_choice_even_when_the_model_picks_speaking(app, client):
    """Live: "Can you raise the tickets for asking Application link?" got "Sure, could you tell me your
    name...". The model first skipped the tool (its reasoning: "ask for name first, then call
    prepare_support_ticket"), then, with the rule fixed, passed method "conversation" on its own."""
    llm = ScriptedLLM(
        call("prepare_support_ticket", category="placement_registration",
             description="Request for application link", method="conversation"),
        "Would you like to fill out a form on the screen, or tell me the details by speaking?",
    )
    app.state.llm = llm
    reply = say(client, "Can you raise the tickets for asking Application link?", input_mode="voice")
    assert llm.calls[0]["tool_choice"] == "required"  # a ticket request: the first call must use a tool
    result = reply["events"][0]["data"]
    assert result["status"] == "choose_method"
    assert "fill out a form on the screen, or tell you the details by speaking" in result["next_step"]
    assert reply["expects"] == "method"
    assert reply["ticket_choice"] == {"student_name": None, "email": None, "category": "placement_registration",
                                      "description": "Request for application link"}
    assert draft_of(app).method is None and stored_tickets(app) == []


def test_live_1_then_choosing_to_speak_asks_for_the_name_and_keeps_the_details(app, client):
    llm = ScriptedLLM(
        call("prepare_support_ticket", category="placement_registration", description="Request for application link"),
        "Would you like a form on the screen, or to tell me the details by speaking?",
        call("prepare_support_ticket", method="conversation"), "Sure. What's your full name?",
    )
    app.state.llm = llm
    say(client, "Can you raise the tickets for asking Application link?", input_mode="voice")
    reply = say(client, "I'll tell you by speaking", input_mode="voice")
    assert "The student chose to give the details here, one at a time." in llm.calls[2]["messages"][0].content
    result = reply["events"][0]["data"]
    assert result["status"] == "collecting" and result["next_step"] == "Ask only for the name."
    assert result["saved"] == {"category": "placement_registration", "description": "Request for application link"}
    assert reply["expects"] == "student_name" and reply["ticket_choice"] is None


def test_live_1_then_choosing_the_form_opens_it_with_the_details_filled_in(app, client):
    llm = ScriptedLLM(
        call("prepare_support_ticket", category="placement_registration", description="Request for application link"),
        "Would you like a form on the screen, or to tell me the details by speaking?",
        call("prepare_support_ticket"), "The form is open on your screen. Check it and press Submit Ticket.",
    )
    app.state.llm = llm
    say(client, "Can you raise the tickets for asking Application link?", input_mode="voice")
    reply = say(client, "the form", input_mode="voice")
    assert reply["ticket_form"] == {"student_name": None, "email": None, "category": "placement_registration",
                                    "description": "Request for application link"}
    assert reply["expects"] is None


def test_live_2_a_form_request_opens_the_form_at_once(app, client):
    """Live: "Can you give me a form for filling Names and another item?" got "Sure, may I have your
    full name, please?". It has no word like "ticket", so the model wasn't made to call a tool and
    answered in its own words. A form request is now a ticket turn, and opens the form."""
    llm = ScriptedLLM(
        call("prepare_support_ticket", method="form"),
        "The form is open on your screen. Fill it in and press Submit Ticket.",
    )
    app.state.llm = llm
    reply = say(client, "Can you give me a form for filling Names and another item?", input_mode="voice")
    assert llm.calls[0]["tool_choice"] == "required"
    assert reply["events"][0]["data"]["status"] == "form_open"
    assert reply["ticket_form"] == {"student_name": None, "email": None, "category": None, "description": None}
    assert reply["ticket_choice"] is None and reply["expects"] is None
    assert stored_tickets(app) == []  # nothing is created until the form is submitted


def test_the_model_reading_the_answer_to_the_choice_as_speaking_is_taken(app, client):
    """Answers that code can't read ("haan, aap hi pooch lo") are left to the model; its "conversation"
    counts because it answers Mira's question."""
    llm = ScriptedLLM(
        call("prepare_support_ticket"), "Form bharna chahenge, ya main yahin pooch loon?",
        call("prepare_support_ticket", method="conversation"), "Theek hai. Aapka poora naam kya hai?",
    )
    app.state.llm = llm
    say(client, "ticket raise karna hai", input_mode="voice")
    reply = say(client, "haan, aap hi pooch lo", input_mode="voice")
    assert draft_of(app).method == "conversation"
    assert reply["expects"] == "student_name"


def test_the_model_passing_speaking_later_without_the_question_is_not_taken(app, client):
    """Only an answer to the question counts: in a later turn, the choice is offered again."""
    llm = ScriptedLLM(
        call("prepare_support_ticket"), "Form, or by speaking?",
        call("search_faqs", query="documents needed"), "You'll usually need your marksheets.",
        call("prepare_support_ticket", method="conversation"), "Would you like the form, or to tell me by speaking?",
    )
    app.state.llm = llm
    say(client, "raise a ticket", input_mode="voice")
    say(client, "wait, what documents do I need for placements?", input_mode="voice")
    reply = say(client, "ok, back to the ticket", input_mode="voice")
    assert reply["events"][0]["data"]["status"] == "choose_method"
    assert draft_of(app).method is None and reply["expects"] == "method"


# ---------- 2. choosing the form ----------

@pytest.mark.parametrize("answer", ["I'll fill out the form", "form please", "फ़ॉर्म भरना है", "Form bharna hai"])
def test_saying_form_opens_it_without_the_model_having_to_pass_the_choice(app, client, answer):
    llm = ScriptedLLM(
        call("prepare_support_ticket"), "Form or by chat?",
        call("prepare_support_ticket"), "The form is open on your screen. Fill it in and press Submit Ticket.",
    )
    app.state.llm = llm
    say(client, "raise a ticket")
    reply = say(client, answer)
    assert "The student chose the ticket form. Call prepare_support_ticket to open it." in llm.calls[2]["messages"][0].content
    assert reply["events"][0]["data"]["status"] == "form_open"
    assert reply["ticket_form"] is not None and reply["expects"] is None
    assert stored_tickets(app) == []  # nothing is created until the form is submitted


def test_the_model_can_pass_the_choice_and_the_form_is_filled_in_with_saved_details(app, client):
    llm = ScriptedLLM(
        call("prepare_support_ticket", student_name="Priya Sharma", email="priya@example.com"), "Thanks. What's it about?",
        call("prepare_support_ticket", method="form"), "Sure, the form is open with your name and email filled in.",
    )
    app.state.llm = llm
    say(client, "Raise a ticket. I'm Priya Sharma, priya@example.com")
    reply = say(client, "Actually, can I just type it all in myself on the screen?")
    assert reply["ticket_form"] == {"student_name": "Priya Sharma", "email": "priya@example.com",
                                    "category": None, "description": None}
    assert "don't ask for the details yourself" in reply["events"][0]["data"]["next_step"]


def test_choosing_to_answer_here_starts_the_spoken_flow_with_the_name(app, client):
    llm = ScriptedLLM(
        call("prepare_support_ticket"), "Form, or here in chat?",
        call("prepare_support_ticket"), "Great. What's your full name?",
    )
    app.state.llm = llm
    say(client, "raise a ticket")
    reply = say(client, "I'll answer here in chat.")
    assert "The student chose to give the details here, one at a time." in llm.calls[2]["messages"][0].content
    assert reply["events"][0]["data"]["next_step"] == "Ask only for the name."
    assert reply["expects"] == "student_name" and reply["ticket_form"] is None


def test_an_unclear_answer_to_the_choice_is_left_to_the_model(app, client):
    llm = ScriptedLLM(
        call("prepare_support_ticket"), "Form, or here in chat?",
        call("prepare_support_ticket"), "Sorry, would you like the form, or to answer here?",
    )
    app.state.llm = llm
    say(client, "raise a ticket")
    reply = say(client, "hmm, whichever is quicker")
    assert reply["events"][0]["data"]["status"] == "choose_method"  # asked again; nothing guessed
    assert reply["ticket_choice"] is not None


@pytest.mark.parametrize(("text", "method"), [
    ("I'll fill out the form", "form"), ("form", "form"), ("Let me fill it in", "form"), ("फ़ॉर्म", "form"),
    ("I'll answer by speaking.", "conversation"), ("I'll answer here in chat.", "conversation"),
    ("let me just tell you", "conversation"), ("Bolkar batana hai.", "conversation"), ("बोलकर बताना है।", "conversation"),
    ("I don't want to fill out the form, I'll tell you", None),  # both: the model decides
    ("my name is Priya", None), ("ok", None),
])
def test_matching_the_answer_to_form_or_speaking(text, method):
    assert match_method(text) == method


# ---------- 3. submitting the form: the same ticket service, rules and response ----------

def test_a_submitted_form_creates_a_real_ticket_and_finishes_the_conversation_draft(app, client):
    llm = ScriptedLLM(call("prepare_support_ticket"), "Form, or here?")
    app.state.llm = llm
    say(client, "raise a ticket")
    response = submit_form(client)
    looked_up = client.get(f"/api/tickets/{response.json()['ticket_id']}")
    assert response.status_code == 201
    body = response.json()
    assert body["student_name"] == "Priya Sharma" and body["status"] == "open" and body["category"] == "documents"
    assert body["email_masked"] == "pr***@example.com" and body["duplicate"] is False
    assert looked_up.status_code == 200  # the returned ID really exists
    [stored] = stored_tickets(app)
    assert stored.channel == "form" and stored.email == "priya.sharma@example.com"
    session = app.state.sessions.get_or_create(SESSION)
    assert session.ticket_draft is None and session.pending_ticket is None
    assert [t.ticket_id for t in session.form_tickets] == [body["ticket_id"]]


def test_after_the_form_mira_knows_the_ticket_and_may_repeat_its_id(app, client):
    holder = {}

    def mention_id(messages):
        return f"Your ticket {holder['id']} is open."

    llm = ScriptedLLM(call("prepare_support_ticket"), "Form, or here?", mention_id)
    app.state.llm = llm
    say(client, "raise a ticket")
    holder["id"] = submit_form(client).json()["ticket_id"]
    reply = say(client, "What was my ticket number again?")
    system = llm.calls[2]["messages"][0].content
    assert f"Created by the student with the ticket form (real tickets, already confirmed to them): {holder['id']} (documents)." in system
    assert "Ticket in progress" not in system  # the draft is finished: nothing left to collect
    assert reply["reply"] == f"Your ticket {holder['id']} is open."  # a real ID: not replaced as unverified


def test_form_and_conversation_tickets_have_the_same_structure(app, client):
    llm = ScriptedLLM(
        call("prepare_support_ticket", **{**FORM, "description": "The portal shows an error on login."}),
        "Shall I create it?",
        call("create_support_ticket"), "Created.",
    )
    app.state.llm = llm
    say(client, "Raise a ticket: Priya Sharma, Priya.Sharma@Example.com, documents, the portal shows an error on login.")
    agent_ticket = say(client, "yes")["events"][0]["data"]
    form_ticket = submit_form(client).json()
    agent_lookup = client.get(f"/api/tickets/{agent_ticket['ticket_id']}").json()
    form_lookup = client.get(f"/api/tickets/{form_ticket['ticket_id']}").json()
    assert agent_lookup.keys() == form_lookup.keys()
    assert {t.channel for t in stored_tickets(app)} == {"agent", "form"}
    columns = [{c: getattr(t, c) is not None for c in ("ticket_id", "student_name", "email", "category",
                                                       "description", "status", "created_at")} for t in stored_tickets(app)]
    assert columns[0] == columns[1]


@pytest.mark.parametrize(("changes", "field"), [
    ({"student_name": ""}, "student_name"),
    ({"email": "priya.example.com"}, "email"),
    ({"email": ""}, "email"),
    ({"category": "billing"}, "category"),
    ({"description": "short"}, "description"),
    ({"description": "x" * 1001}, "description"),
])
def test_an_invalid_form_is_refused_field_by_field_and_keeps_the_draft(app, client, changes, field):
    llm = ScriptedLLM(call("prepare_support_ticket", student_name="Priya"), "Thanks. Your email?")
    app.state.llm = llm
    say(client, "raise a ticket, I'm Priya")
    response = submit_form(client, **changes)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert [d["field"] for d in error["details"]] == [field]
    assert "priya.example.com" not in response.text  # the input is never echoed back
    assert stored_tickets(app) == []
    assert draft_of(app).student_name == "Priya"  # nothing changed in the conversation


def test_an_incomplete_form_lists_every_missing_field(client):
    response = client.post("/api/tickets", params={"session_id": SESSION}, json={"student_name": "Priya Sharma"})
    assert response.status_code == 422
    assert sorted(d["field"] for d in response.json()["error"]["details"]) == ["category", "description", "email"]


def test_submitting_the_form_twice_returns_the_same_ticket(app, client):
    first = submit_form(client)
    second = submit_form(client)
    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json()["duplicate"] is True and second.json()["ticket_id"] == first.json()["ticket_id"]
    assert len(stored_tickets(app)) == 1
    assert len(app.state.sessions.get_or_create(SESSION).form_tickets) == 1


def test_a_form_sent_while_mira_is_answering_is_refused_before_anything_is_saved(app, client):
    session = app.state.sessions.acquire(SESSION)
    try:
        response = submit_form(client)
    finally:
        app.state.sessions.release(session)
    retried = submit_form(client)
    assert response.status_code == 409 and response.json()["error"]["code"] == "turn_in_progress"
    assert retried.status_code == 201
    assert len(stored_tickets(app)) == 1


def test_the_api_without_a_session_is_unchanged(app, client):
    response = submit_form(client, session=None)
    bad = client.post("/api/tickets", params={"session_id": "bad id!"}, json=FORM)
    assert response.status_code == 201
    assert stored_tickets(app)[0].channel == "api"
    assert bad.status_code == 422


# ---------- 4. cancelling the form ----------

def test_cancelling_the_form_discards_the_draft_and_keeps_the_conversation(app, client):
    llm = ScriptedLLM(
        call("prepare_support_ticket", student_name="Priya"), "Thanks. Your email?",
        "Sure, what would you like to know?",
    )
    app.state.llm = llm
    say(client, "raise a ticket, I'm Priya")
    cancelled = client.delete(f"/api/chat/sessions/{SESSION}/ticket-draft")
    again = client.delete(f"/api/chat/sessions/{SESSION}/ticket-draft")
    say(client, "never mind, I have another question")
    assert (cancelled.status_code, again.status_code) == (204, 204)
    session = app.state.sessions.get_or_create(SESSION)
    assert session.ticket_draft is None and session.turns == 2  # the conversation is kept
    assert llm.calls[-1]["tool_choice"] == "auto"  # nothing forces the ticket on afterwards
    assert stored_tickets(app) == []


def test_cancelling_while_mira_is_answering_is_refused(app, client):
    session = app.state.sessions.acquire(SESSION)
    try:
        response = client.delete(f"/api/chat/sessions/{SESSION}/ticket-draft")
    finally:
        app.state.sessions.release(session)
    assert response.status_code == 409


# ---------- 5. read-backs of heard details ----------

def spoken_ticket(*script):
    """A scripted model for a spoken ticket: it first offers the choice (form or speaking), then `script`.
    The test's first message asks for a ticket; the next one chooses speaking, often with a detail."""
    return ScriptedLLM(call("prepare_support_ticket"), "Would you like a form, or to tell me by speaking?", *script)


def spoken_name_flow(app, client, answer):
    llm = spoken_ticket(
        call("prepare_support_ticket", student_name="Muhammad Wasim"), "I heard Muhammad Wasim. Is that right?",
        call("prepare_support_ticket"), "Next question.",
    )
    app.state.llm = llm
    say(client, "raise a ticket", input_mode="voice")
    first = say(client, "by speaking. My name is Muhammad Wasim", input_mode="voice")
    second = say(client, answer, input_mode="voice")
    return llm, first, second


def test_a_heard_name_is_read_back_and_a_yes_moves_on_to_the_email(app, client):
    llm, first, second = spoken_name_flow(app, client, "yes, that's right")
    assert first["events"][0]["data"]["status"] == "checking"
    assert first["events"][0]["data"]["next_step"] == (
        'Speech recognition can mishear, so read back the name "Muhammad Wasim" exactly as saved and ask if '
        "that is right. Ask nothing else yet."
    )
    assert first["expects"] == "student_name"
    assert "The student confirmed the name you read back." in llm.calls[4]["messages"][0].content
    assert second["events"][0]["data"]["next_step"] == "Ask only for the email."
    assert second["expects"] == "email"


def test_a_no_to_the_read_back_clears_the_name_so_it_is_asked_again(app, client):
    llm, _, second = spoken_name_flow(app, client, "no")
    assert "The student said the name you read back is wrong, so it was cleared" in llm.calls[4]["messages"][0].content
    assert second["events"][0]["data"]["next_step"] == "Ask only for the name."
    assert draft_of(app).student_name is None


def test_a_yes_that_goes_on_to_the_next_detail_counts_as_a_yes(app, client):
    llm = spoken_ticket(
        call("prepare_support_ticket", student_name="Priya Sharma"), "I heard Priya Sharma, right?",
        call("prepare_support_ticket", email="priya at gmail dot com"), "That's priya@gmail.com, right?",
    )
    app.state.llm = llm
    say(client, "raise a ticket", input_mode="voice")
    say(client, "I'll tell you. I'm Priya Sharma", input_mode="voice")
    reply = say(client, "yes, and my email is priya at gmail dot com", input_mode="voice")
    assert draft_of(app).to_check == ("email",)  # the name is checked; the new email is read back
    assert reply["expects"] == "email"
    assert "read back the email priya@gmail.com" in reply["events"][0]["data"]["next_step"]


def test_going_on_to_the_next_detail_without_objecting_accepts_the_read_back(app, client):
    llm = spoken_ticket(
        call("prepare_support_ticket", student_name="Priya Sharma"), "I heard Priya Sharma, right?",
        call("prepare_support_ticket", category="documents"), "Got it. Please describe the problem.",
    )
    app.state.llm = llm
    say(client, "raise a ticket", input_mode="voice")
    say(client, "I'll tell you. I'm Priya Sharma", input_mode="voice")
    reply = say(client, "it's about my documents", input_mode="voice")
    assert draft_of(app).to_check == ()
    assert reply["events"][0]["data"]["next_step"] == "Ask only for the email."


def test_a_corrected_name_is_read_back_again(app, client):
    llm = spoken_ticket(
        call("prepare_support_ticket", student_name="Vasim"), "I heard Vasim, right?",
        call("prepare_support_ticket", student_name="Wasim Khan"), "Sorry! I heard Wasim Khan, right?",
    )
    app.state.llm = llm
    say(client, "raise a ticket", input_mode="voice")
    say(client, "by speaking. I'm Vasim", input_mode="voice")
    reply = say(client, "No, it's Wasim Khan", input_mode="voice")
    assert draft_of(app).student_name == "Wasim Khan"
    assert reply["expects"] == "student_name" and draft_of(app).to_check == ("student_name",)


def test_typed_details_are_not_read_back(app, client):
    llm = spoken_ticket(call("prepare_support_ticket", student_name="Muhammad Wasim", email="wasim@gmail.com"), "What's it about?")
    app.state.llm = llm
    say(client, "raise a ticket", input_mode="text")
    reply = say(client, "here in chat: Muhammad Wasim, wasim@gmail.com", input_mode="text")
    assert reply["events"][0]["data"]["next_step"] == "Ask only for the category."
    assert draft_of(app).to_check == ()


def test_a_heard_name_and_email_together_are_read_back_together(app, client):
    llm = spoken_ticket(call("prepare_support_ticket", student_name="Priya Sharma", email="priya@gmail.com"), "Right?")
    app.state.llm = llm
    say(client, "ticket please", input_mode="voice")
    reply = say(client, "I'll tell you: Priya Sharma, priya at gmail dot com", input_mode="voice")
    assert 'read back the name "Priya Sharma" and the email priya@gmail.com exactly as saved and ask if they are right' \
        in reply["events"][0]["data"]["next_step"]


def test_re_sending_a_saved_name_does_not_read_it_back_again(app, client):
    llm = spoken_ticket(
        call("prepare_support_ticket", student_name="Priya Sharma"), "I heard Priya Sharma, right?",
        call("prepare_support_ticket"), "What's your email?",
        call("prepare_support_ticket", student_name="Priya Sharma", email="priya@gmail.com"), "That's priya@gmail.com, right?",
    )
    app.state.llm = llm
    say(client, "raise a ticket", input_mode="voice")
    say(client, "I'll tell you. I'm Priya Sharma", input_mode="voice")
    say(client, "yes", input_mode="voice")
    say(client, "priya at gmail dot com", input_mode="voice")
    assert draft_of(app).to_check == ("email",)


def test_the_summary_replaces_a_read_back_when_the_last_detail_completes_the_ticket(app, client):
    llm = ScriptedLLM(
        call("prepare_support_ticket", category="documents", description="My marksheet upload keeps failing."),
        "Would you like a form, or to tell me the rest by speaking?",
        call("prepare_support_ticket", student_name="Priya Sharma", email="priya@gmail.com"),
        "Priya Sharma, priya@gmail.com, documents. Would you like me to create this support ticket?",
    )
    app.state.llm = llm
    say(client, "raise a ticket about documents: my marksheet upload keeps failing", input_mode="voice")
    reply = say(client, "Priya Sharma, priya at gmail dot com", input_mode="voice")
    assert reply["events"][0]["data"]["status"] == "awaiting_confirmation"
    assert reply["expects"] == "confirmation" and draft_of(app).to_check == ()


def test_a_failed_turn_restores_the_read_back(app, client):
    llm = spoken_ticket(
        call("prepare_support_ticket", student_name="Priya Sharma"), "I heard Priya Sharma, right?",
        LLMUnavailableError("groq: timeout"),
    )
    app.state.llm = llm
    say(client, "raise a ticket", input_mode="voice")
    say(client, "I'll tell you. I'm Priya Sharma", input_mode="voice")
    failed = client.post("/api/chat", json={"session_id": SESSION, "message": "no", "input_mode": "voice"})
    assert failed.status_code == 503
    # The student never got an answer to their "no", so nothing it changed is kept.
    assert draft_of(app).student_name == "Priya Sharma" and draft_of(app).to_check == ("student_name",)


@pytest.mark.parametrize(("text", "answer"), [
    ("yes", "yes"), ("yes that's right", "yes"), ("haan sahi hai", "yes"), ("हाँ सही है", "yes"),
    ("yes, and my email is priya at gmail dot com", "yes"),
    ("no", "no"), ("nahi", "no"), ("no, it's Wasim", "no"),
    ("yes but it's spelled with two e's", "unclear"), ("Wasim Khan", "unclear"), ("", "unclear"),
])
def test_reading_the_answer_to_a_read_back(text, answer):
    assert classify_readback(text) == answer


def test_ticket_notes_for_the_form(app):
    session = app.state.sessions.get_or_create(SESSION)
    session.ticket_draft = TicketDraft(method="form", updated_turn=1)
    assert "The ticket form is open on the student's screen" in ticket_note(session, 3)
    session.ticket_draft = None
    assert ticket_note(session, 3) is None
    session.record_form_ticket("CC-ABC234", "documents")
    assert ticket_note(session, 3).endswith("CC-ABC234 (documents).")


# ---------- spoken copy of a read-back ----------

@pytest.mark.parametrize(("reply", "spoken"), [
    ("I heard wasim_khan@gmail.com. Is that right?", "I heard wasim underscore khan at gmail dot com. Is that right?"),
    ("So it's priya.sharma-7@college.edu.in, right?", "So it's priya dot sharma dash 7 at college dot edu dot in, right?"),
    ("Your email: d***@example.com", "Your email: d… @example.com."),  # masked emails are unchanged
])
def test_an_email_is_spoken_the_way_a_person_reads_it_out(reply, spoken):
    assert to_speech_text(reply, "en") == spoken
