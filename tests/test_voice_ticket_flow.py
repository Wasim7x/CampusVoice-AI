"""Voice conversation pass: conversational tickets, topic changes, spoken replies, unsure speech.

A scripted LLM plays the model (it cannot be relied on to misbehave on cue); the registry, ticket
tools, database, sessions, prompts and speech helpers are real. What is checked here is what the
code guarantees: details are kept and checked one at a time, a paused ticket keeps its details but
can never be created by a stray "yes", lists are spoken as sentences, and unsure transcripts reach
the model with an instruction to check rather than guess.
"""

import json
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import create_app
from app.models.ticket import Ticket
from app.services.llm.base import LLMResponse, ToolCall
from app.services.prompt_builder import SPEECH_UNCERTAIN_HINT
from app.services.session_store import ConversationSession
from app.services.speech_text import to_speech_text
from app.services.stt import Transcript, WhisperSTT, context_names, whisper_prompt
from app.services.ticket_fields import check_field, match_category, normalize_spoken_email
from app.tools.registry import ToolContext
from tests.conftest import make_settings
from tests.fakes import ScriptedLLM

SESSION = "voice-ticket-session"


def call(name, **args):
    return LLMResponse(content=None, finish_reason="tool_calls",
                       tool_calls=[ToolCall(id=f"call_{name}", name=name, arguments=json.dumps(args))])


@pytest.fixture
def app():
    from app.database.session import init_db

    application = create_app(make_settings())
    init_db(application.state.engine)
    application.state.placements.today = lambda: date(2026, 12, 19)
    return application


def say(client, message, input_mode="text", **extra):
    response = client.post("/api/chat", json={"session_id": SESSION, "message": message, "input_mode": input_mode, **extra})
    assert response.status_code == 200, response.text
    return response.json()


def last_section(llm, call_index):
    system = llm.calls[call_index]["messages"][0].content
    return system[system.index("## This message"):]


def tickets(app):
    with app.state.session_factory() as db:
        return list(db.scalars(select(Ticket)))


def run_tool(app, session, name, args=None, *, turn, message=""):
    context = ToolContext(session=session, user_message=message, turn=turn)
    result = app.state.tool_registry.execute(ToolCall(id="c1", name=name, arguments=json.dumps(args or {})), context)
    return json.loads(result.to_message_content())


# ---------- one detail at a time ----------

@pytest.mark.parametrize("spoken, address, confirm", [
    ("priya dot sharma at gmail dot com", "priya.sharma@gmail.com", False),
    ("Priya7x at the rate gmail.com.", "priya7x@gmail.com", False),
    ("p r i y a 7 x at gmail dot com", "priya7x@gmail.com", False),  # spelled out: joining is not a guess
    ("priya underscore s at example dot com", "priya_s@example.com", False),
    ("priya.sharma@gmail.com", "priya.sharma@gmail.com", False),
    ("priya sharma@gmail.com", "priyasharma@gmail.com", True),  # a gap between words: could be a dot
])
def test_spoken_email_forms_become_plain_addresses(spoken, address, confirm):
    check = check_field("email", spoken, [])
    assert (check.value, check.confirm, check.error) == (address, confirm, None)


def test_a_bad_email_is_reported_without_guessing():
    check = check_field("email", "priya at gmail", [])
    assert check.value is None and "valid email" in check.error
    assert normalize_spoken_email("priya at gmail").address == "priya@gmail"  # only the format changed


@pytest.mark.parametrize("words, category", [
    ("placement_registration", "placement_registration"),
    ("technical issue", "technical"),
    ("the portal login isn't working", "technical"),
    ("Documents", "documents"),
    ("my marksheet", "documents"),
    ("eligibility", "eligibility"),
    ("registration", "placement_registration"),
    ("something else", "other"),
    ("दस्तावेज़", "documents"),
])
def test_everyday_category_words_map_to_internal_categories(words, category):
    assert match_category(words).category == category


def test_an_ambiguous_category_is_asked_not_guessed():
    placement = match_category("Placement")
    assert placement.category is None
    assert placement.options == ["placement_registration", "eligibility"]
    assert match_category("hostel food").category is None and not match_category("hostel food").options


# ---------- the ticket tools across turns ----------

def test_details_are_saved_one_at_a_time_and_only_the_missing_ones_are_asked(app):
    session = ConversationSession(session_id="s-tools-1", last_active=0.0)
    offered = run_tool(app, session, "prepare_support_ticket", {"student_name": "Priya"}, turn=1)["data"]
    assert offered["status"] == "choose_method"  # the name is kept, but first: the form, or here?
    first = run_tool(app, session, "prepare_support_ticket", {"method": "conversation"}, turn=2)["data"]
    assert first["status"] == "collecting"
    assert first["still_needed"] == ["email", "category", "description"]
    assert first["next_step"] == "Ask only for the email."

    # The surname comes in the next turn: the model saves the combined name; the email stays.
    run_tool(app, session, "prepare_support_ticket", {"email": "priya dot sharma at gmail dot com"}, turn=3)
    second = run_tool(app, session, "prepare_support_ticket", {"student_name": "Priya Sharma"}, turn=4)["data"]
    assert second["saved"] == {"student_name": "Priya Sharma", "email": "priya.sharma@gmail.com"}
    assert session.pending_ticket is None  # nothing to confirm yet: details are missing

    unclear = run_tool(app, session, "prepare_support_ticket", {"category": "placement"}, turn=5)["data"]
    assert "category" in unclear["still_needed"]
    assert "placement registration or eligibility" in unclear["next_step"]


def test_an_invalid_detail_keeps_the_others_and_names_only_itself(app):
    session = ConversationSession(session_id="s-tools-2", last_active=0.0)
    body = run_tool(app, session, "prepare_support_ticket",
                    {"student_name": "Priya Sharma", "email": "priya at gmail", "category": "documents"}, turn=1)
    assert body["ok"] is False
    assert body["error"].startswith("Not saved: email: Please enter a valid email address")
    assert "Saved so far: name, category" in body["error"]
    assert session.ticket_draft.saved() == {"student_name": "Priya Sharma", "category": "documents"}


def test_a_paused_ticket_keeps_its_details_but_a_later_yes_cannot_create_it(app):
    session = ConversationSession(session_id="s-tools-3", last_active=0.0)
    details = {"student_name": "Priya Sharma", "email": "priya@example.com", "category": "technical",
               "description": "The placement portal logs me out when I upload my resume."}
    assert run_tool(app, session, "prepare_support_ticket", details, turn=1)["data"]["status"] == "awaiting_confirmation"
    session.expire_pending(4)  # the student talked about other things in turns 2 and 3
    assert session.pending_ticket is None
    assert session.ticket_draft.saved() == details
    assert run_tool(app, session, "create_support_ticket", turn=4, message="yes")["ok"] is False
    assert tickets(app) == []

    # Coming back: no arguments shows the saved summary again; only then can a yes create it.
    again = run_tool(app, session, "prepare_support_ticket", turn=5)["data"]
    assert again["status"] == "awaiting_confirmation" and again["summary"]["email"] == "priya@example.com"
    assert run_tool(app, session, "create_support_ticket", turn=6, message="yes please")["ok"] is True
    assert len(tickets(app)) == 1
    assert session.ticket_draft is None and session.pending_ticket is None


def test_an_incomplete_ticket_can_never_be_created(app):
    session = ConversationSession(session_id="s-tools-4", last_active=0.0)
    run_tool(app, session, "prepare_support_ticket", {"student_name": "Priya", "email": "priya@example.com"}, turn=1)
    assert run_tool(app, session, "create_support_ticket", turn=2, message="yes")["ok"] is False
    assert tickets(app) == []


def test_cancel_discards_the_collected_details(app):
    session = ConversationSession(session_id="s-tools-5", last_active=0.0)
    run_tool(app, session, "prepare_support_ticket", {"student_name": "Priya"}, turn=1)
    assert run_tool(app, session, "cancel_support_ticket", turn=2)["data"] == {"cancelled": True, "ticket_created": False}
    assert session.ticket_draft is None


# ---------- a whole conversation through the API ----------

def test_a_conversational_ticket_with_a_topic_change_and_a_resume(app):
    description = "The placement registration page shows an error when I submit."
    llm = ScriptedLLM(
        call("prepare_support_ticket"), "Would you like a form, or to tell me the details by speaking?",  # 1
        call("prepare_support_ticket"), "Sure. What's your name?",                                   # 1b
        call("prepare_support_ticket", student_name="Priya"), "Thanks, Priya. What's your email?",   # 2
        call("prepare_support_ticket", student_name="Priya Sharma", email="priya dot sharma at gmail dot com"),
        "Got it. What is the issue related to?",                                                     # 3
        call("prepare_support_ticket", category="placement"),
        "Is this about placement registration, eligibility, or something else?",                     # 4
        call("prepare_support_ticket", category="registration"), "And what's going wrong?",          # 5
        call("search_faqs", query="documents needed for placement"), "You'll usually need...",       # 6
        call("search_placement_records", role_keywords="AI", batch="2027"), "There's one...",       # 7
        call("create_support_ticket"), "There's no ticket waiting for confirmation.",                # 8 (misbehaving)
        call("prepare_support_ticket", description=description),
        "Here's the summary... Would you like me to create this support ticket?",                    # 9
        call("create_support_ticket"), lambda m: "Done.",                                            # 10
    )
    app.state.llm = llm
    with TestClient(app) as client:
        say(client, "I want to raise a ticket", "voice")
        say(client, "I'll tell you by speaking", "voice")
        say(client, "Priya", "voice")
        third = say(client, "Sharma. Priya Sharma. My email is priya dot sharma at gmail dot com", "voice")
        assert third["events"][0]["data"]["saved"]["email"] == "priya.sharma@gmail.com"
        fourth = say(client, "Placement", "voice")
        assert "ask_category" not in fourth["events"][0]["data"]  # surfaced as the next step instead
        say(client, "Registration", "voice")
        say(client, "Let's talk about something else. What documents do I need?", "voice")
        say(client, "Any AI internships for 2027?", "voice")
        stray = say(client, "yes", "voice")
        assert stray["events"][0]["ok"] is False and "No ticket is waiting" in stray["events"][0]["error"]
        assert tickets(app) == []
        summary = say(client, "Okay, let's finish my ticket. The registration page shows an error when I submit.", "voice")
        assert summary["pending_ticket"] == {
            "student_name": "Priya Sharma", "email": "priya.sharma@gmail.com",
            "category": "placement_registration", "description": description,
            "question": "Would you like me to create this support ticket?",
        }
        done = say(client, "Yes", "voice")
        assert done["events"][0]["ok"] is True
        [ticket] = tickets(app)
        assert (ticket.student_name, ticket.email, ticket.category) == ("Priya Sharma", "priya.sharma@gmail.com", "placement_registration")

    # What the model was told at the start of each turn about the unfinished ticket.
    calls_per_turn = [0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20]
    notes = [last_section(llm, i) for i in calls_per_turn]
    assert "Ticket" not in notes[0]  # no ticket yet
    assert "The student chose to give the details here, one at a time." in notes[1]
    del notes[1]  # from here, notes[i] is the note for the same turn as before the choice step (pass 6)
    assert 'Ticket in progress. Saved: name "Priya".' in notes[2]
    assert 'The name is one word so far' in notes[2] and '("Priya" plus that part)' in notes[2]
    assert 'name "Priya Sharma"' in notes[3] and "one word so far" not in notes[3]
    assert "Still needed: category, description" in notes[4]
    assert "Ticket in progress" in notes[5]  # the student changes the topic in this turn...
    assert "A ticket is on hold" in notes[6] and "Don't mention it" in notes[6]  # ...so after it, it waits
    assert 'email "priya.sharma@gmail.com"' in notes[8] and "Still needed: description" in notes[8]
    assert "you just showed the summary" in notes[9]
    assert description not in notes[9]  # the student's free text is not copied into the system prompt


# ---------- replies glued together by the model ----------

def test_replies_glued_together_are_cut_at_the_first_question(app):
    # Live run, 19 Dec 2026: gpt-oss wrote two replies in one answer, the glued text stayed in the
    # history, and the next answer was seven questions in a row.
    glued = "Got it. What's your email address?Please share your email address."
    runaway = ("Thanks, Priya. Could you share your email address?Okay, what category does your issue fall "
               "under?Got it. Please give a brief description.I'm sorry, I need a valid email address.")
    llm = ScriptedLLM(glued, runaway)
    app.state.llm = llm
    with TestClient(app) as client:
        first = say(client, "Priya.", "voice")
        second = say(client, "Sharma.", "voice")
    assert first["reply"] == "Got it. What's your email address?"
    assert second["reply"] == "Thanks, Priya. Could you share your email address?"
    history = [m.content for m in llm.calls[1]["messages"] if m.role == "assistant"]
    assert history == ["Got it. What's your email address?"]  # the glued text never reaches the next turn


@pytest.mark.parametrize("text", [
    "You need a B.Tech or M.Tech degree, or a Ph.D. Anything else?",
    "Your email is Priya.Sharma@gmail.com, right?",
    "There's a role at Demo Analytics Co. and one at Demo Vision AI. Which one?",
    "It needs Node.js and SQL. See https://example.com/Placement for more.",
    "आपका नाम प्रिया है। क्या आपका ईमेल बताएँगी?",
])
def test_ordinary_replies_are_not_cut(text):
    from app.services.agent import _first_reply

    assert _first_reply(text) == text


def test_glued_pieces_before_the_question_are_kept_with_a_space():
    from app.services.agent import _first_reply

    assert _first_reply("Sure.Here are two at Demo Vision AI.Which one?Okay.") == (
        "Sure. Here are two at Demo Vision AI. Which one?")
    assert _first_reply("ठीक है।क्या आपका ईमेल बताएँगी?ठीक है।") == "ठीक है। क्या आपका ईमेल बताएँगी?"


# ---------- the prompt for voice ----------

def test_voice_turns_ask_for_replies_written_for_listening(app):
    llm = ScriptedLLM("Hi!", "Sure.")
    app.state.llm = llm
    with TestClient(app) as client:
        say(client, "Hello", "voice")
        say(client, "Hello", "text")
    voice, text = last_section(llm, 0), last_section(llm, 1)
    assert "Write for listening" in voice and "no lists, numbering" in voice and "at most one question" in voice
    assert "don't silently swap in your own guess" in voice
    assert "Write for listening" not in text


def test_an_unsure_transcript_tells_the_model_to_check_instead_of_guessing(app):
    llm = ScriptedLLM("Did you mean computer vision internships?", "Sure.", "Sure.")
    app.state.llm = llm
    with TestClient(app) as client:
        say(client, "computer fishing internships", "voice", speech_uncertain=True)
        say(client, "computer vision internships", "voice")
        say(client, "typed text", "text", speech_uncertain=True)  # only voice turns can be unsure
    assert SPEECH_UNCERTAIN_HINT in last_section(llm, 0)
    assert SPEECH_UNCERTAIN_HINT not in last_section(llm, 1)
    assert SPEECH_UNCERTAIN_HINT not in last_section(llm, 2)


def test_the_list_rule_differs_for_text_and_voice(app):
    rules = app.state.tool_registry.capability_text()
    assert "then in text chat a numbered list" in rules
    assert 'by voice, a sentence (see "This message")' in rules


# ---------- the spoken copy of a reply ----------

LIST_REPLY = """I found 3 internships for the 2027 batch (DEMO DATA):

1. Data Analyst Intern – Demo Analytics Co.
2. NLP Engineer Intern – Demo Language AI
3. Computer Vision Intern – Demo Vision AI

Which one would you like to hear more about?"""


def test_a_list_of_opportunities_is_spoken_as_one_sentence():
    spoken = to_speech_text(LIST_REPLY)
    assert spoken == (
        "I found 3 internships for the 2027 batch (demo data): Data Analyst Intern at Demo Analytics Co., "
        "NLP Engineer Intern at Demo Language AI, and Computer Vision Intern at Demo Vision AI. "
        "Which one would you like to hear more about?"
    )
    assert "–" not in spoken and "1." not in spoken


@pytest.mark.parametrize("language, joined", [
    ("hinglish", "Demo Analytics Co. mein Data Analyst Intern, Demo Language AI mein NLP Engineer Intern aur Demo Vision AI mein Computer Vision Intern."),
    ("hi", "Demo Analytics Co. में Data Analyst Intern, Demo Language AI में NLP Engineer Intern और Demo Vision AI में Computer Vision Intern।"),
])
def test_spoken_lists_join_in_the_reply_language(language, joined):
    assert joined in to_speech_text(LIST_REPLY, language)


def test_only_short_lists_of_one_kind_are_joined():
    assert to_speech_text("Matches:\n- Data Analyst Intern – Demo Analytics Co.\n- NLP Engineer Intern – Demo Language AI") == (
        "Matches: Data Analyst Intern at Demo Analytics Co. and NLP Engineer Intern at Demo Language AI.")
    # Items with more than one sentence keep a pause each, as before.
    assert to_speech_text("You need:\n- Resume. Bring two copies.\n- ID card") == "You need: Resume. Bring two copies. ID card."
    # A dash that isn't "role - company" is not turned into "at".
    assert to_speech_text("Bring:\n- Resume – one page\n- ID card") == "Bring: Resume – one page and ID card."


# ---------- speech recognition context (Whisper) ----------

def test_names_from_miras_last_reply_guide_the_spelling():
    reply = ("There's a Data Analyst internship at Demo Analytics Co., and a Computer Vision Intern role at "
             "Demo Vision AI (DEMO DATA). Which one would you like? Your CGPA must be 8.0.")
    assert context_names(reply) == ["Data Analyst", "Demo Analytics Co.", "Computer Vision Intern", "Demo Vision AI", "CGPA"]
    assert whisper_prompt("auto", reply).endswith("Demo Vision AI, CGPA.")
    assert whisper_prompt("auto", "Sure. What's your email address?") == whisper_prompt("auto")  # no names


def test_whisper_request_carries_the_context_names():
    requests = []
    stt = WhisperSTT(api_key="gsk_TEST", model="whisper-large-v3", base_url="https://stt.test/v1",
                     transport=httpx.MockTransport(lambda r: requests.append(r) or httpx.Response(
                         200, json={"text": "the one at Demo Vision AI", "segments": []})))
    stt.transcribe(b"\x1aE" + b"\x00" * 4000, "audio/webm", "auto", context="Computer Vision Intern at Demo Vision AI.")
    assert "Demo Vision AI" in requests[0].content.decode("utf-8", errors="replace")


def test_the_stt_endpoint_passes_the_conversations_last_reply_as_context():
    app = create_app(make_settings(stt_provider="groq_whisper", groq_api_key="gsk_TEST"))
    seen = {}

    class RecordingSTT:
        def transcribe(self, audio, content_type, language, context=""):
            seen["context"] = context
            return Transcript(text="the first one", confidence="high", language=language)

    app.state.stt = RecordingSTT()
    app.state.llm = ScriptedLLM("There's a Data Analyst Intern role at Demo Analytics Co.")
    with TestClient(app) as client:
        client.post("/api/chat", json={"session_id": SESSION, "message": "internships?"})
        audio = b"\x1aE" + b"\x00" * 4000
        ok = client.post(f"/api/stt?language=auto&session_id={SESSION}", content=audio, headers={"Content-Type": "audio/webm"})
        assert ok.status_code == 200
        assert "Demo Analytics Co." in seen["context"]
        client.post("/api/stt?language=auto&session_id=unknown-session", content=audio, headers={"Content-Type": "audio/webm"})
        assert seen["context"] == ""  # another conversation's words are never used
        assert client.post("/api/stt?session_id=bad id!", content=audio, headers={"Content-Type": "audio/webm"}).status_code == 422
