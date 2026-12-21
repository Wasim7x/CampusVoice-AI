"""Conversation flow: tickets are saved as they are collected, nothing is asked twice, no narration.

Found in a live run (Groq openai/gpt-oss-120b, voice mode, 2026-12-21) before this pass:
  - "Can you raise a ticket?" -> the model asked for the name WITHOUT calling
    prepare_support_ticket, and went on collecting details in its own words for four turns. The
    server saved nothing, so the per-turn ticket note (saved / still needed) never appeared.
  - The name arrived in two turns ("Muhammad", then "Wasim": the recognizer ended the turn at the
    pause). The model asked for the email twice and the ticket was created for "Wasim".
  - A reply ended in "…with placement registration.Okay.": the model answering for the student.

What the code now guarantees (a scripted LLM plays the model; tools, sessions and the API are real):
  1. While a ticket is asked for or being collected, the first model call of the turn must call a
     tool (tool_choice "required"), so every detail goes through the server's draft.
  2. Each reply says what it expects next (`expects`), from the server's ticket state, so the page
     can wait longer for a name, an email or a description.
  3. Narration ("Waiting for user response"), a filler after the closing question, and a reply
     glued after a request are removed from what is shown and spoken.
"""

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.agent import _first_reply, _without_stage_directions
from app.services.llm.base import LLMBadResponseError, LLMResponse, ToolCall
from app.services.prompt_builder import INPUT_HINTS
from app.tools.ticket_tools import is_rest_of_name
from tests.conftest import make_settings
from tests.fakes import ScriptedLLM

SESSION = "conversation-flow-session"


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


def say(client, message, input_mode="voice"):
    response = client.post("/api/chat", json={"session_id": SESSION, "message": message, "input_mode": input_mode})
    assert response.status_code == 200, response.text
    return response.json()


def choices(llm, start=0):
    return [c["tool_choice"] for c in llm.calls[start:]]


# ---------- 1. a ticket conversation always goes through the server's draft ----------

def test_a_whole_ticket_conversation_requires_a_tool_each_turn_and_says_what_it_expects(app):
    """The spoken flow from the pass 6 brief: choose how -> name -> "is that right?" -> email ->
    "is that right?" -> category -> description -> summary -> yes -> created."""
    llm = ScriptedLLM(
        call("prepare_support_ticket"), "Sure. Would you like to fill out a form, or tell me the details by speaking?",
        call("prepare_support_ticket"), "Great. May I have your full name?",
        call("prepare_support_ticket", student_name="Muhammad Wasim"), "I heard Muhammad Wasim. Is that right?",
        call("prepare_support_ticket"), "Thanks. What's your email address?",
        call("prepare_support_ticket", email="wasim dot khan at gmail dot com"), "That's wasim.khan@gmail.com, right?",
        call("prepare_support_ticket"), "Got it. What's the issue about?",
        call("prepare_support_ticket", category="placement registration"), "What went wrong, in a sentence?",
        call("prepare_support_ticket", description="The registration form keeps showing an error"),
        "I have Muhammad Wasim, wasim.khan@gmail.com, a registration problem. Would you like me to create this support ticket?",
        call("create_support_ticket"), "Done! Your ticket is created.",
    )
    app.state.llm = llm
    with TestClient(app) as client:
        replies = [say(client, m) for m in (
            "Can you raise a ticket?", "I'll answer by speaking.", "Muhammad Wasim", "yes",
            "wasim dot khan at gmail dot com", "yes that's right",
            "it's about placement registration", "The registration form keeps showing an error", "yes",
        )]
    # The first call of every turn had to call a tool; the call after the tool result was free.
    assert choices(llm) == ["required", "auto"] * 9
    assert [r["expects"] for r in replies] == [
        "method", "student_name", "student_name", "email", "email", "category", "description", "confirmation", None,
    ]
    assert replies[0]["ticket_choice"] == {"student_name": None, "email": None, "category": None, "description": None}
    assert replies[2]["events"][0]["data"]["status"] == "checking"  # the heard name is read back
    assert replies[3]["events"][0]["data"]["next_step"] == "Ask only for the email."
    assert replies[-1]["events"][0]["data"]["ticket_created"] is True
    assert replies[-1]["events"][0]["data"]["email_masked"].endswith("@gmail.com")


def test_the_ticket_note_keeps_a_name_given_in_two_parts(app):
    """The recognizer may still end a turn at a pause. The draft keeps "Muhammad", and the next turn's
    prompt tells the model to save the whole name, so it is not replaced by "Wasim"."""
    llm = ScriptedLLM(
        call("prepare_support_ticket"), "Would you like a form, or to tell me the details by speaking?",
        call("prepare_support_ticket"), "May I have your full name?",
        call("prepare_support_ticket", student_name="Muhammad"), "Thanks, Muhammad. What's your email address?",
        call("prepare_support_ticket", student_name="Muhammad Wasim"), "Got it, Muhammad Wasim. What's your email address?",
    )
    app.state.llm = llm
    with TestClient(app) as client:
        say(client, "Can you raise a ticket?")
        say(client, "by speaking")
        say(client, "Muhammad")
        third = say(client, "Wasim")
    note = llm.calls[6]["messages"][0].content
    assert 'The name is one word so far: if the student now gives another part of it, save the whole name ("Muhammad" plus that part).' in note
    assert llm.calls[6]["tool_choice"] == "required"
    assert third["events"][0]["data"]["saved"]["student_name"] == "Muhammad Wasim"
    # Heard by voice, so the whole name is read back before the email is asked for.
    assert 'read back the name "Muhammad Wasim"' in third["events"][0]["data"]["next_step"]
    assert third["expects"] == "student_name"


def rejected():
    return LLMBadResponseError("groq: HTTP 400 (tool_use_failed)")


def test_a_rejected_forced_call_is_asked_again_without_forcing_and_the_next_turn_stays_forced(app):
    """Live (2026-12-21): Groq rejected the forced first call of "Can you raise a ticket?" twice
    (400 tool_use_failed) and the student got "Sorry, I had trouble answering that"."""
    llm = ScriptedLLM(
        rejected(), "Sure, may I have your name, please?",
        call("prepare_support_ticket", student_name="Muhammad Wasim"), "Thanks. Would you like a form, or to tell me the rest?",
    )
    app.state.llm = llm
    with TestClient(app) as client:
        first = say(client, "Can you raise a ticket?")
        second = say(client, "Muhammad Wasim")
    assert first["reply"] == "Sure, may I have your name, please?"
    assert choices(llm) == ["required", "auto", "required", "auto"]
    assert second["events"][0]["data"]["saved"] == {"student_name": "Muhammad Wasim"}
    # The name is kept, and the student still chooses how to give the rest (it fills in the form).
    assert second["expects"] == "method" and second["ticket_choice"]["student_name"] == "Muhammad Wasim"


def test_after_a_rejected_forced_call_that_used_a_tool_the_next_turn_is_free(app):
    llm = ScriptedLLM(
        rejected(), call("get_ticket_status", ticket_id="CC-ABCDEF"), "I couldn't find a ticket with that ID.",
        "You're welcome!",
    )
    app.state.llm = llm
    with TestClient(app) as client:
        say(client, "What's the status of my ticket CC-ABCDEF?")
        say(client, "thanks")
    assert choices(llm) == ["required", "auto", "auto", "auto"]


def test_a_rejected_call_that_was_not_forced_still_fails_honestly(app):
    app.state.llm = ScriptedLLM(rejected())
    with TestClient(app) as client:
        response = client.post("/api/chat", json={"session_id": SESSION, "message": "Any AI internships?"})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "llm_bad_response"


def test_a_surname_said_alone_is_added_to_a_one_word_name(app):
    """The live run after the first fixes: the tool was called, but with "Wasim" in place of
    "Muhammad" (the note to combine them was ignored), and the email was asked for again."""
    llm = ScriptedLLM(
        call("prepare_support_ticket"), "Would you like a form, or to tell me the details by speaking?",
        call("prepare_support_ticket"), "Sure, may I have your name, please?",
        call("prepare_support_ticket", student_name="Muhammad"), "Got it. Could you share your email address?",
        call("prepare_support_ticket", student_name="Wasim"), "Thanks, Muhammad Wasim. And your email address?",
    )
    app.state.llm = llm
    with TestClient(app) as client:
        say(client, "Can you raise a ticket?")
        say(client, "I'll tell you")
        say(client, "Muhammad")
        third = say(client, "Wasim.")
    result = third["events"][0]["data"]
    assert result["saved"]["student_name"] == "Muhammad Wasim"
    assert result["next_step"] == (
        'Saved as the rest of the name: Muhammad Wasim. Speech recognition can mishear, so read back the '
        'name "Muhammad Wasim" exactly as saved and ask if that is right. Ask nothing else yet.'
    )
    assert third["expects"] == "student_name"


def test_a_corrected_name_still_replaces_the_old_one(app):
    llm = ScriptedLLM(
        call("prepare_support_ticket"), "May I have your name?",
        call("prepare_support_ticket", student_name="Muhammad"), "Thanks, Muhammad. What's your email address?",
        call("prepare_support_ticket", student_name="Wasim"), "Sorry about that, Wasim. What's your email address?",
    )
    app.state.llm = llm
    with TestClient(app) as client:
        say(client, "Raise a ticket")
        say(client, "Muhammad")
        third = say(client, "No, it's Wasim")
    assert third["events"][0]["data"]["saved"]["student_name"] == "Wasim"


@pytest.mark.parametrize(("saved", "given", "message", "previous_reply", "joined"), [
    ("Priya", "Sharma", "Sharma.", "Got it. What's your email address?", True),
    ("Muhammad", "Wasim", "wasim", "Thanks, Muhammad. What's your email address?", True),
    ("Muhammad", "Wasim", "No, it's Wasim", "Thanks. What's your email address?", False),  # a correction
    ("Muhammad", "Wasim", "Wasim", "Sorry, could you repeat your name?", False),  # asked for the name again
    ("Rahul", "Verma", "Verma", "Aapka poora naam kya hai?", False),
    ("राहुल", "वर्मा", "वर्मा", "आपका नाम क्या है?", False),
    ("Muhammad", "Wasim Khan", "Wasim Khan", "What's your email address?", False),  # a whole new name
    ("Muhammad Wasim", "Khan", "Khan", "What's your email address?", False),  # already more than one word
    ("Muhammad", "muhammad", "muhammad", "What's your email address?", False),  # the same name again
    (None, "Wasim", "Wasim", "May I have your name?", False),
])
def test_when_a_single_word_counts_as_the_rest_of_the_name(saved, given, message, previous_reply, joined):
    assert is_rest_of_name(saved, given, message, previous_reply) is joined


def test_ordinary_questions_and_a_ticket_on_hold_leave_the_choice_to_the_model(app):
    llm = ScriptedLLM(
        call("search_placement_records", batch="2027"), "There are five internships for the 2027 batch.",
        call("prepare_support_ticket", student_name="Priya"), "Thanks, Priya. What's your email address?",
        call("search_faqs", query="documents"), "You'll usually need your resume and marksheets.",
        "You're welcome!",
    )
    app.state.llm = llm
    with TestClient(app) as client:
        first = say(client, "What opportunities are there for the 2027 batch?")
        say(client, "I need a ticket, my name is Priya")
        detour = say(client, "Actually, which documents do I need for registration?")  # answering? the model decides
        later = say(client, "thanks")  # the ticket is on hold now: nothing forces a tool
    assert first["expects"] is None
    assert choices(llm) == ["auto", "auto", "required", "auto", "required", "auto", "auto"]
    assert detour["expects"] is None  # no ticket tool ran this turn
    assert later["events"] == []


def test_a_status_question_with_the_word_ticket_may_use_any_tool(app):
    llm = ScriptedLLM(call("get_ticket_status", ticket_id="CC-ABC234"), "I couldn't find that ticket.")
    app.state.llm = llm
    with TestClient(app) as client:
        reply = say(client, "What's the status of my ticket CC-ABC234?")
    assert choices(llm) == ["required", "auto"]
    assert reply["events"][0]["tool"] == "get_ticket_status"
    assert reply["expects"] is None


def test_hindi_and_hinglish_ticket_requests_also_require_a_tool(app):
    llm = ScriptedLLM(
        call("prepare_support_ticket"), "Zaroor. Aapka poora naam kya hai?",
        call("prepare_support_ticket"), "ज़रूर। आपका पूरा नाम क्या है?",
    )
    app.state.llm = llm
    with TestClient(app) as client:
        say(client, "mera ek ticket bana do")
        client.delete(f"/api/chat/sessions/{SESSION}")
        say(client, "मेरी शिकायत दर्ज कर दीजिए")
    assert choices(llm) == ["required", "auto", "required", "auto"]


# ---------- 2. what is shown and spoken: no narration, nothing after the question ----------

@pytest.mark.parametrize(("raw", "clean"), [
    ("Please describe the issue. (Waiting for user response)", "Please describe the issue."),
    ("What's your email address? Waiting for user response.", "What's your email address?"),
    ("Thanks! *waits for your answer* What's your email?", "Thanks! What's your email?"),
    ("[Awaiting the student's reply] Would you like me to create this support ticket?",
     "Would you like me to create this support ticket?"),
    ("Got it. What's your email address? Okay.", "Got it. What's your email address?"),
])
def test_narration_and_a_filler_after_the_question_are_removed(raw, clean):
    assert _without_stage_directions(raw) == clean


@pytest.mark.parametrize("text", [
    "I'm still waiting for the placement cell's response on that, sorry.",
    "Here are five internships (awaiting approval) for you.",
    "Okay, the deadline is 15 January 2027. Want to hear its eligibility?",
    "Sure? Yes.",
])
def test_ordinary_sentences_are_never_changed(text):
    assert _without_stage_directions(text) == text


@pytest.mark.parametrize(("raw", "clean"), [
    # The live replies (2026-12-21), word for word:
    ("The record doesn’t include an application link, so I don’t have one to share.",
     "The listing doesn’t include an application link, so I don’t have one to share."),
    ("The record doesn’t specify a minimum CGPA, stipend or application deadline.",
     "The listing doesn’t specify a minimum CGPA, stipend or application deadline."),
    ("The application link isn’t listed in the record; you can check with the Training & Placement cell.",
     "The application link isn’t listed; you can check with the Training & Placement cell."),
    ("The deadline isn't mentioned in this record.", "The deadline isn't mentioned."),
    ("Its records show two roles.", "Its listings show two roles."),
])
def test_talk_about_the_record_becomes_the_listing(raw, clean):
    assert _without_stage_directions(raw) == clean


@pytest.mark.parametrize("text", [
    "That internship is part of the demo data: it's a demo record, not an official posting.",
    "I searched the placement records and found three internships.",
    "For the record, the deadline has passed.",
    "There's no application link listed for it.",
])
def test_other_mentions_of_records_are_left_alone(text):
    assert _without_stage_directions(text) == text


def test_a_glued_reply_after_a_request_is_cut_even_without_a_question_mark():
    assert _first_reply("Please describe the issue you're facing with placement registration.Okay.") == (
        "Please describe the issue you're facing with placement registration."
    )
    assert _first_reply("Thanks, Muhammad.Could you share your email address?Thanks.") == (
        "Thanks, Muhammad. Could you share your email address?"
    )


def test_the_same_reply_glued_twice_is_said_once():
    # Seen live (2026-12-21), after the ticket was created.
    assert _first_reply("Your ticket has been created with ID CC-SQFGEM.Your ticket has been created with ID CC-SQFGEM.") == (
        "Your ticket has been created with ID CC-SQFGEM."
    )
    assert _first_reply("Done.Your ticket ID is CC-SQFGEM.Done.") == "Done. Your ticket ID is CC-SQFGEM."


def test_the_spoken_copy_is_cleaned_too(app):
    llm = ScriptedLLM(call("prepare_support_ticket"), "May I have your full name? (Waiting for user response)")
    app.state.llm = llm
    with TestClient(app) as client:
        reply = say(client, "Raise a ticket please")
    assert reply["reply"] == "May I have your full name?"
    assert reply["speech_text"] == "May I have your full name?"


# ---------- 3. what the model is told about sounding natural ----------

def test_the_voice_hint_asks_for_a_count_grouped_by_area_and_a_natural_summary():
    voice = INPUT_HINTS["voice"]
    assert "give the count and group them by area in one flowing sentence" in voice
    assert "rather than naming every company" in voice
    assert "say the two or three most useful facts and offer the rest" in voice
    assert "Read a ticket summary back as one natural sentence." in voice


def test_the_ticket_rules_no_longer_say_then_wait(app):
    rules = app.state.tool_registry.capability_text()
    assert "then wait" not in rules  # the model narrated it: "Waiting for user response"
    # Live (2026-12-21) the model reasoned "ask for name first, then call prepare_support_ticket": the
    # rules said "one question at a time" and "call it in every turn they give a detail".
    assert "call prepare_support_ticket right away, even with no details" in rules
    assert "never pick the first question yourself" in rules and "one question at a time" not in rules
    assert 'method "form" if they ask for a form, "conversation" only once they choose to answer here' in rules
