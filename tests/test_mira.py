"""Mira: automatic language detection through the agent, and the voice path through the same agent.

A scripted LLM plays the model; detection, prompts, sessions, the confirmation guard, the ticket
service and the database are real. "Voice" here means what the browser sends after speech
recognition: the transcript with input_mode="voice". Real speech can't be tested here (see
docs/TESTING.md for the manual checks).
"""

import json
import re
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.main import create_app
from app.models.ticket import Ticket
from app.services.agent import Agent
from app.services.llm.base import LLMResponse, LLMUnavailableError, ToolCall
from app.services.prompt_builder import load_system_template
from app.services.session_store import ConversationSession
from app.tools.registry import ToolRegistry
from tests.conftest import make_settings
from tests.fakes import ScriptedLLM

SESSION = "mira-test-session-01"


def system_prompt(llm: ScriptedLLM, call: int) -> str:
    return llm.calls[call]["messages"][0].content


def make_agent(llm):
    return Agent(llm=llm, registry=ToolRegistry(), system_template=load_system_template(), today=lambda: date(2026, 12, 19))


# ---------- the agent follows the student's language, turn by turn ----------

def test_agent_follows_language_switches_and_keeps_context_for_short_replies():
    llm = ScriptedLLM("Sure.", "ज़रूर।", "ठीक है।", "Theek hai.", "Of course.")
    agent = make_agent(llm)
    session = ConversationSession(session_id="s", last_active=0.0)
    turns = [
        ("Tell me about placement opportunities.", "en", "words", "reply in English"),
        ("Achha, ab mujhe eligibility criteria Hindi mein samjhao.", "hi", "request", "just asked you to use Hindi"),
        ("ok", "hi", "context", "too short to show a language, so continue in Hindi"),
        ("Mujhe registration ka process bhi batao", "hinglish", "words", "reply in Hinglish using Roman letters"),
        ("What is the deadline for Demo Company?", "en", "words", "reply in English"),
    ]
    for index, (text, language, reason, hint) in enumerate(turns):
        result = agent.run_turn(session, text)
        assert (result.language, result.language_reason) == (language, reason), text
        assert hint in system_prompt(llm, index), text
        assert session.language == language


def test_system_prompt_introduces_mira_and_the_latest_language_rule():
    llm = ScriptedLLM("Hello!")
    make_agent(llm).run_turn(ConversationSession(session_id="s", last_active=0.0), "Hi")
    system = system_prompt(llm, 0)
    assert "You are Mira, the AI assistant of CampusConnect" in system
    # The per-turn decision is in the last section, the instruction a model follows most reliably.
    last_section = system.rsplit("## ", 1)[-1]
    assert last_section.startswith("This message")
    assert "Language for this reply: The student" in last_section
    assert "When the student's LATEST message switches language" in system
    assert 'Very short replies such as "ok"' in system
    assert "feminine form" in system  # natural Hindi for a persona named Mira
    assert "$" not in system


def test_a_failed_turn_does_not_change_the_conversation_language():
    agent = make_agent(ScriptedLLM("Sure.", LLMUnavailableError("down")))
    session = ConversationSession(session_id="s", last_active=0.0)
    agent.run_turn(session, "Tell me about placement opportunities.")
    with pytest.raises(LLMUnavailableError):
        agent.run_turn(session, "मुझे प्लेसमेंट के बारे में बताओ")
    assert session.language == "en"  # only completed turns count


# ---------- through the API ----------

@pytest.fixture
def app():
    application = create_app(make_settings())
    application.state.placements.today = lambda: date(2026, 12, 18)
    return application


@pytest.fixture
def client(app):
    # Kept open for the whole test: closing it shuts down the in-memory database.
    with TestClient(app) as test_client:
        yield test_client


def say(client, message, input_mode="text", session=SESSION):
    response = client.post("/api/chat", json={"session_id": session, "message": message, "input_mode": input_mode})
    assert response.status_code == 200, response.text
    return response.json()


def test_api_reports_the_language_and_why(app):
    app.state.llm = ScriptedLLM("Okay.", "ठीक है।", "ठीक है।")
    with TestClient(app) as client:
        first = say(client, "Tell me about placement opportunities.")
        second = say(client, "Hindi mein samjhao please")
        third = say(client, "ok")
    assert (first["language"], first["language_reason"]) == ("en", "words")
    assert (second["language"], second["language_reason"]) == ("hi", "request")
    assert (third["language"], third["language_reason"]) == ("hi", "context")


@pytest.mark.parametrize(("message", "language", "snippet"), [
    ("Hello Mira", "en", "I'm Mira"),
    ("मुझे कैंपस प्लेसमेंट के लिए क्या करना होगा?", "hi", "प्लेसमेंट के सवाल"),
    ("Mujhe placement registration ka process samjhao.", "hinglish", "placement ke sawaal"),
])
def test_mock_mode_replies_in_the_detected_language(message, language, snippet):
    with TestClient(create_app(make_settings())) as client:
        body = say(client, message, input_mode="voice")
    assert body["source"] == "mock" and body["language"] == language
    assert body["reply"].startswith("[Mock mode]") and snippet in body["reply"]
    assert snippet in body["speech_text"]
    if language == "hi":
        assert re.search(r"[\u0900-\u097F]", body["speech_text"])  # spoken by a Hindi voice in the browser


def test_mock_mode_follows_a_language_request():
    with TestClient(create_app(make_settings())) as client:
        body = say(client, "Please reply in Hindi, what is the placement process?")
    assert body["language"] == "hi" and re.search(r"[\u0900-\u097F]", body["reply"])


# ---------- tickets through voice: the same confirmation rules as text ----------

DETAILS = {
    "student_name": "Demo Student",
    "email": "demo.student@example.com",
    "category": "placement_registration",
    "description": "The placement registration page shows an error when I submit.",
}
ASK = "I have Demo Student, demo.student@example.com, placement registration error. Would you like me to create this support ticket?"


def call(name, args=None):
    return LLMResponse(content=None, finish_reason="tool_calls",
                       tool_calls=[ToolCall(id="call_1", name=name, arguments=json.dumps(args or {}))])


def report(messages) -> str:
    result = json.loads([m for m in messages if m.role == "tool"][-1].content)
    return f"Your ticket {result['data']['ticket_id']} is created." if result["ok"] else f"Not created: {result['error']}"


def tickets(app) -> int:
    with app.state.session_factory() as db:
        return db.scalar(select(func.count()).select_from(Ticket))


SPOKEN_REQUEST = ("I want to raise a ticket. My name is Demo Student, email demo dot student at example dot com, "
                  "the registration page shows an error")


@pytest.mark.parametrize("spoken_yes", ["Yes Mira, please create it", "yes", "हाँ, बना दो", "haan bana do"])
def test_spoken_yes_creates_the_ticket_only_after_it_was_asked(app, client, spoken_yes):
    llm = ScriptedLLM(call("prepare_support_ticket", DETAILS), ASK, call("create_support_ticket"), report)
    app.state.llm = llm
    asked = say(client, SPOKEN_REQUEST, input_mode="voice")
    assert asked["pending_ticket"]["email"] == "demo.student@example.com"
    assert tickets(app) == 0  # preparing creates nothing
    done = say(client, spoken_yes, input_mode="voice")
    created = done["events"][0]
    assert created["tool"] == "create_support_ticket" and created["ok"] is True
    assert re.fullmatch(r"CC-[A-Z0-9]{6}", created["data"]["ticket_id"])
    assert created["data"]["ticket_id"] in done["reply"]
    assert tickets(app) == 1
    assert "came from speech recognition" in system_prompt(llm, 0)


@pytest.mark.parametrize("unclear", ["um maybe later", "yes but change my email", "Mira"])
def test_unclear_spoken_answer_cannot_create_a_ticket_even_if_the_model_tries(app, client, unclear):
    # A misbehaving model calls create_support_ticket anyway: the code guard refuses.
    app.state.llm = ScriptedLLM(call("prepare_support_ticket", DETAILS), ASK, call("create_support_ticket"), report)
    say(client, SPOKEN_REQUEST, input_mode="voice")
    body = say(client, unclear, input_mode="voice")
    assert body["events"][0]["ok"] is False
    assert tickets(app) == 0


def test_spoken_no_cancels_the_draft(app, client):
    app.state.llm = ScriptedLLM(call("prepare_support_ticket", DETAILS), ASK,
                                call("cancel_support_ticket"), "Okay, no ticket was created.")
    say(client, SPOKEN_REQUEST, input_mode="voice")
    body = say(client, "No, don't create it", input_mode="voice")
    assert body["events"][0]["tool"] == "cancel_support_ticket"
    assert body["pending_ticket"] is None and tickets(app) == 0


def test_voice_and_text_turns_share_one_conversation(app):
    llm = ScriptedLLM("Which company?", "Noted.", "Sure.")
    app.state.llm = llm
    with TestClient(app) as client:
        say(client, "What is the CGPA cut-off?", input_mode="voice")
        say(client, "Demo Company", input_mode="text")
        say(client, "and the deadline?", input_mode="voice")
    third_call = [(m.role, m.content) for m in llm.calls[2]["messages"][1:]]
    assert third_call == [
        ("user", "What is the CGPA cut-off?"), ("assistant", "Which company?"),
        ("user", "Demo Company"), ("assistant", "Noted."),
        ("user", "and the deadline?"),
    ]
