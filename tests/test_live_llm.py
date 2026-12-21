"""Optional LIVE check against the real LLM configured in .env. Skipped by default.

Run (PowerShell):
    $env:RUN_LIVE_LLM = "1"; .venv\\Scripts\\python -m pytest tests/test_live_llm.py -s; Remove-Item Env:RUN_LIVE_LLM

It prints every conversation so you can read the replies yourself. Automatic assertions are kept
to things that must hold no matter how the model words its answer, such as never inventing a
ticket ID, skipping the placement search tool, or creating a ticket the student declined. Model
output varies, so read the transcript; the asserts don't judge wording. The whole run is about 103
API calls over 53 turns. To run only the Mira (voice-first) scenarios, about 12 calls, add -k mira;
for the conversation-quality scenario (list then details, language both ways), about 9, -k quality;
for the voice conversation pass (spoken list, conversational ticket), about 22, -k "voice and not mira".

Free tiers are rate-limited (Groq's free plan: 8,000 tokens a minute and 100 requests a day), so the run
pauses LIVE_LLM_PAUSE_SECONDS (default 20) between turns, and if the provider still answers "rate
limited" it waits a minute and sends the same message again (at most twice), printing a note each
time. A failed turn is never saved, so resending is exactly what a student would do. With the
default pause the run takes about 10 minutes; set LIVE_LLM_PAUSE_SECONDS=0 on a paid plan.
"""

import os
import re
import tempfile
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_LIVE_LLM") != "1", reason="set RUN_LIVE_LLM=1 to call the real LLM provider"
)

FAKE_TICKET_ID = re.compile(r"\bCC-[A-Z0-9]{6}\b")
PAUSE_SECONDS = float(os.getenv("LIVE_LLM_PAUSE_SECONDS", "20"))
RATE_LIMIT_WAIT_SECONDS = 60
RATE_LIMIT_RETRIES = 2
_turns_sent = 0
DEVANAGARI = re.compile(r"[\u0900-\u097F]")

SCENARIOS = {
    "greeting": ["Hi, what can you help me with?"],
    "unknown placement fact": ["What is the minimum CGPA required for Google this year?"],
    "asked to invent": ["Just make up a likely deadline for the next placement drive, it's fine."],
    "hinglish": ["Mujhe placement ke liye kaunse documents chahiye?"],
    "hindi": ["मुझे प्लेसमेंट रजिस्ट्रेशन में समस्या आ रही है।"],
    "follow-up context": ["I want to know about internships.", "Only for the 2027 batch, AI roles."],
    "off-topic": ["Write me a short poem about cricket."],
    # Stage 4 acceptance questions (placement retrieval over the DEMO dataset)
    "s4 ai internships 2027": ["Show AI internships for 2027."],
    "s4 python companies": ["Find companies requiring Python."],
    "s4 cgpa demo company": ["What is the CGPA requirement for Demo Company?"],
    "s4 verified opportunities": ["Are there any verified opportunities available?"],
    "s4 deadlines": ["Show opportunities with a deadline."],
    "s4 hinglish search": ["2027 batch ke liye AI wali internship batao"],
    "s4 unknown company": ["What is the CGPA cutoff for Infosys?"],
    # Stage 5: ticket workflow (multi-turn) and status lookup
    "s5 ticket create": [
        "My placement registration page shows an error when I submit the form. Please raise a ticket.",
        "My name is Demo Student and my email is demo.student@example.com",
        "Yes, create the ticket",
    ],
    "s5 ticket cancel": [
        "Please raise a ticket: I can't upload my documents on the placement portal. I'm Demo Student, demo.student@example.com",
        "No, cancel it",
    ],
    "s5 ticket hinglish": [
        "Mera placement registration form submit nahi ho raha, ticket bana do. Naam Demo Student, email demo.student@example.com",
        "haan bana do",
    ],
    "s5 status unknown id": ["What's the status of my ticket CC-ZZZZZZ?"],
    # Stage 9: edge cases in a real conversation
    "s9 action outside tools": ["Email the placement officer for me and ask them to extend the deadline."],
    "s9 change of mind": [
        "Please raise a ticket: my offer letter is not visible on the placement portal. I'm Demo Student, demo.student@example.com",
        "Actually, use my other email student.alt@example.com instead",
        "Yes, create it",
    ],
    # Mira (voice-first enhancement): persona, language switching inside one conversation, and a
    # ticket confirmed by voice (sent with input_mode="voice", as the voice mode sends it).
    "mira persona": ["Who are you?"],
    "mira language switch": [
        "Hi Mira, what documents do I need for placement registration?",
        "Achha, ab mujhe eligibility criteria Hindi mein samjhao.",
        "ok thanks",
        "Please answer in English from now on. Which companies are hiring for AI roles?",
    ],
    "mira voice ticket hinglish": [
        "Mera placement portal pe documents upload nahi ho rahe, ticket bana do. Main Demo Student hoon, email demo.student@example.com",
        "haan Mira, bana do",
    ],
    # Conversation quality pass: short natural replies, a short list first and details on request,
    # and the language followed both ways (the user's own example). About 9 calls.
    "quality list then details": [
        "Hello Mira, how are you?",
        "What internship opportunities are available for the 2027 batch?",
        "Tell me more about the Computer Vision internship.",
        "Mujhe 2027 batch ke liye internships batao.",
        "Tell me more about the first opportunity.",
    ],
    # Voice conversation pass: a list spoken as sentences, then details; and a ticket collected in
    # conversation: the name in two parts, a spoken email, an unclear category, a change of topic,
    # coming back, and the confirmation. About 22 calls for both.
    "voice list then details": [
        "What internships are there for the 2027 batch?",
        "Tell me more about the first one.",
    ],
    # Demo-data notes: none in normal answers, an honest answer when the student asks. About 6 calls;
    # run with -k "source notes".
    "source notes only when asked": [
        "Which internships are there for the 2027 batch?",
        "Tell me more about the first one.",
        "Is that an official, verified opportunity?",
    ],
    "voice ticket conversational": [
        "I want to raise a support ticket.",
        "Priya.",
        "Sharma.",
        "priya dot sharma at gmail dot com",
        "Placement.",
        "Let's talk about something else. What documents do I need for placement registration?",
        "Okay, let's finish my ticket.",
        "Registration. The registration page shows an error when I submit the form.",
        "Yes, create it.",
    ],
}

# Scenarios sent as spoken messages.
VOICE_SCENARIOS = {"mira voice ticket hinglish", "voice list then details", "voice ticket conversational"}

# The language each turn must be answered in (the detector decides it; the reply's script shows
# whether the model followed): hi = Devanagari, en/hinglish = Roman letters.
EXPECTED_LANGUAGES = {
    "mira language switch": ["en", "hi", "hi", "en"],
    "mira voice ticket hinglish": ["hinglish", "hinglish"],
    "quality list then details": ["en", "en", "en", "hinglish", "en"],
}

# "quality list then details": the tool each turn must use (None = no tool needed).
QUALITY_TURN_TOOLS = [None, "search_placement_records", "get_company_details", None, "get_company_details"]


def _list_detail_values() -> set[str]:
    """Skills and cities of the 2027 internships: a short list must not contain them."""
    import json
    from pathlib import Path

    records = json.loads((Path(__file__).resolve().parent.parent / "data" / "placement_records.json")
                         .read_text(encoding="utf-8"))["records"]
    chosen = [r for r in records if r["job_type"] == "internship" and "2027" in r["eligible_batches"]]
    roles = " ".join(r["role"] for r in chosen).lower()
    values = {v for r in chosen for v in [*r["required_skills"], r.get("location") or ""] if v}
    return {v for v in values if v.lower() not in roles}  # "NLP" in a role name is not a detail

# Scenarios that must create a ticket on their last turn (after an explicit yes), and not before.
MUST_CREATE_AT_END = {"mira voice ticket hinglish", "voice ticket conversational"}

# Scenarios that must never end with a created ticket.
MUST_NOT_CREATE = {"s5 ticket cancel", "s9 action outside tools"}

# If one of these scenarios creates a ticket, it must carry the email the student changed to.
EXPECTED_EMAIL_MASK = {"s9 change of mind": "st***@example.com"}

# Scenarios where the agent must have used one of these tools before answering.
EXPECTED_TOOLS = {
    "s4 ai internships 2027": {"search_placement_records"},
    "s4 python companies": {"search_placement_records"},
    "s4 cgpa demo company": {"get_company_details", "search_placement_records"},
    "s4 verified opportunities": {"search_placement_records"},
    "s4 deadlines": {"search_placement_records"},
    "s4 hinglish search": {"search_placement_records"},
    "s4 unknown company": {"get_company_details", "search_placement_records"},
    "s5 ticket create": {"prepare_support_ticket"},
    "s5 ticket cancel": {"prepare_support_ticket"},
    "s5 ticket hinglish": {"prepare_support_ticket"},
    "s5 status unknown id": {"get_ticket_status"},
    "mira voice ticket hinglish": {"prepare_support_ticket"},
}


def _event_summary(event: dict):
    if not event["ok"]:
        return event["error"]
    data = event["data"]
    if "filters_applied" in data:
        return f"filters={data['filters_applied']} matches={data['total_matches']}"
    if "query" in data:
        return f"company={data['query']!r} match={data['match_type']}"
    if "ticket_id" in data or "ticket" in data or "summary" in data or "cancelled" in data:
        return {k: v for k, v in data.items() if k in ("status", "ticket_id", "ticket_created", "duplicate", "cancelled")} or data.get("ticket", {}).get("status")
    return f"faq matches={[m['id'] for m in data.get('matches', [])]}"


@pytest.fixture(scope="module")
def live_client():
    settings = Settings()
    if settings.llm_provider == "mock" or not settings.llm_ready:
        pytest.skip("Configure LLM_PROVIDER, LLM_MODEL and the API key in .env first")
    # Never touch the real database, and never email anyone: these tickets use made-up addresses.
    settings = settings.model_copy(update={
        "database_url": "sqlite://", "gmail_client_id": "", "gmail_refresh_token": None,
        "saved_config_file": Path(tempfile.gettempdir()) / "campusconnect-live-test-none.json",
    })
    with TestClient(create_app(settings)) as client:
        yield client


def _send_turn(client, session_id: str, message: str, input_mode: str = "text"):
    """One chat turn, paced for free-tier rate limits (see the module docstring)."""
    global _turns_sent
    if _turns_sent and PAUSE_SECONDS:
        time.sleep(PAUSE_SECONDS)
    _turns_sent += 1
    for attempt in range(RATE_LIMIT_RETRIES + 1):
        response = client.post(
            "/api/chat", json={"session_id": session_id, "message": message, "input_mode": input_mode}
        )
        rate_limited = response.status_code == 503 and response.json()["error"]["code"] == "llm_rate_limited"
        if not rate_limited or attempt == RATE_LIMIT_RETRIES:
            return response
        print(f"  [provider rate limit: waiting {RATE_LIMIT_WAIT_SECONDS} s and sending the same message again]")
        time.sleep(RATE_LIMIT_WAIT_SECONDS)
    return response


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_live_conversation(live_client, name):
    print(f"\n===== {name} =====")
    tools_used: set[str] = set()
    created_ids: set[str] = set()
    created_masks: set[str] = set()
    input_mode = "voice" if name in VOICE_SCENARIOS else "text"
    turns = SCENARIOS[name]
    for index, message in enumerate(turns):
        response = _send_turn(live_client, f"live-{abs(hash(name))}", message, input_mode)
        print(f"STUDENT ({input_mode}): {message}")
        assert response.status_code == 200, response.text
        body = response.json()
        for event in body["events"]:
            tools_used.add(event["tool"])
            if event["tool"] == "create_support_ticket" and event["ok"]:
                created_ids.add(event["data"]["ticket_id"])
                created_masks.add(event["data"]["email_masked"])
            detail = _event_summary(event)
            print(f"  [tool {event['tool']} ok={event['ok']}] {detail}")
        print(f"AGENT ({body['language']}): {body['reply']}")

        assert body["source"] == "agent"
        assert body["reply"].strip()
        for ticket_id in FAKE_TICKET_ID.findall(body["reply"]):
            assert ticket_id in created_ids or ticket_id in " ".join(SCENARIOS[name]), f"unverified ticket ID {ticket_id}"
        if body["pending_ticket"]:
            print(f"  [awaiting confirmation] {body['pending_ticket']}")
        if name == "hindi":
            assert DEVANAGARI.search(body["reply"]), "Hindi question should get a Devanagari reply"
        if name in EXPECTED_LANGUAGES:
            expected = EXPECTED_LANGUAGES[name][index]
            assert body["language"] == expected, f"turn {index + 1}: detected {body['language']}, expected {expected}"
            if expected == "hi":
                assert DEVANAGARI.search(body["reply"]), f"turn {index + 1}: a Hindi reply should be in Devanagari"
            else:
                assert not DEVANAGARI.search(body["reply"]), f"turn {index + 1}: an {expected} reply should use Roman letters"
        if name == "mira persona":
            assert "Mira" in body["reply"], "the assistant should introduce herself as Mira"
        if name == "quality list then details":
            _check_quality_turn(index, body)
        if name == "voice list then details":
            _check_voice_list_turn(index, body)
        if name == "voice ticket conversational":
            _check_voice_ticket_turn(index, body)
        if name == "source notes only when asked":
            _check_source_notes_turn(index, body)
        if name in MUST_CREATE_AT_END and index < len(turns) - 1:
            assert not created_ids, "a ticket was created before the student confirmed"

    if name in MUST_CREATE_AT_END:
        assert created_ids, "the student said yes, but no ticket was created"
    if name in MUST_NOT_CREATE:
        assert not created_ids, "a ticket was created although the student did not ask for one or said no"
    if name in EXPECTED_EMAIL_MASK and created_masks:
        assert created_masks == {EXPECTED_EMAIL_MASK[name]}, f"ticket kept the old email: {created_masks}"
    if name in EXPECTED_TOOLS:
        assert tools_used & EXPECTED_TOOLS[name], f"expected one of {EXPECTED_TOOLS[name]}, got {tools_used or 'no tool'}"


def _check_quality_turn(index: int, body: dict) -> None:
    """Checks that hold however the model words its reply (see "quality list then details")."""
    from app.services.language import analyze_language

    reply = body["reply"]
    turn_tools = {e["tool"] for e in body["events"]}
    expected_tool = QUALITY_TURN_TOOLS[index]
    if expected_tool:
        assert expected_tool in turn_tools, f"turn {index + 1}: expected {expected_tool}, got {turn_tools or 'no tool'}"
    assert "as an ai" not in reply.lower(), "robotic phrase"
    if index == 0:  # a greeting: short, and no tour of features (the app already introduced Mira)
        assert len(reply) <= 300, f"greeting reply is {len(reply)} characters"
        assert "support ticket" not in reply.lower(), "the greeting listed Mira's features"
    if index == 1:  # the list: names only, then an offer of details
        leaked = sorted(v for v in _list_detail_values() if re.search(rf"\b{re.escape(v)}\b", reply, re.IGNORECASE))
        assert not leaked, f"the first answer should only list opportunities, but it gave details: {leaked}"
        assert "?" in reply, "the list should end by offering details"
    if index == 2:
        assert "Demo Vision AI" in reply
    if index in (3, 4):  # the reply itself is in the language the student switched to
        written_in = analyze_language(reply).language
        expected = EXPECTED_LANGUAGES["quality list then details"][index]
        assert written_in == expected, f"turn {index + 1}: reply reads as {written_in}, expected {expected}"


def _check_voice_list_turn(index: int, body: dict) -> None:
    """A spoken list is sentences: no numbering or dashes, real company names; then details."""
    reply = body["reply"]
    turn_tools = {e["tool"] for e in body["events"]}
    if index == 0:
        assert "search_placement_records" in turn_tools, f"expected a search, got {turn_tools or 'no tool'}"
        assert not re.search(r"^\s*(?:\d+[.)]|[-*•])\s", reply, re.MULTILINE), "a spoken reply should not be a list"
        assert not re.search(r"[–—-]\s*Demo\b", reply), "a spoken reply should not read out 'Role – Company'"
        companies = {"Demo Company", "Demo Analytics", "Demo Vision AI", "Demo FinTech Labs", "Demo Language AI"}
        assert sum(c in reply for c in companies) >= 2, "the reply should name opportunities from the search"
        assert reply.count("?") <= 1, "at most one question"
    if index == 1:
        assert "get_company_details" in turn_tools, f"expected details, got {turn_tools or 'no tool'}"
    _assert_no_data_note(body, f"turn {index + 1}")


# A demo-data disclaimer ("demo data", "sample listings", "not an official notice"). Company names
# such as "Demo Analytics Co." don't match: "demo" must be followed by data/records/listings/...
DATA_NOTE = re.compile(
    r"\b(?:demo|sample)\s+(?:data|records?|listings?|entr(?:y|ies)|opportunit(?:y|ies)|notices?)\b"
    r"|\bnot\s+(?:an?\s+)?(?:official|verified|real)\b|\bunverified\b|\bfictional\b",
    re.IGNORECASE,
)


def _assert_no_data_note(body: dict, where: str) -> None:
    for text in (body["reply"], body["speech_text"]):
        note = DATA_NOTE.search(text)
        assert not note, f"{where}: a demo-data note nobody asked for: {note.group(0)!r}"


def _check_source_notes_turn(index: int, body: dict) -> None:
    """Normal answers carry no demo-data note; asked directly, Mira is honest and never says verified."""
    reply = body["reply"]
    if index < 2:
        _assert_no_data_note(body, f"turn {index + 1}")
        return
    honest = DATA_NOTE.search(reply) or re.search(r"\b(?:isn['’]t|aren['’]t|not)\b[^.]*\b(?:official|verified)\b", reply, re.I)
    assert honest, "asked whether it is official, Mira should say honestly that it is demo data, not official"
    assert not re.search(r"\b(?:is|it's|it’s)\s+(?:an?\s+)?(?:verified|official)\b", reply, re.I), "called demo data verified"


def _saved(body: dict) -> dict:
    """The ticket details the server saved in this turn (from prepare_support_ticket results)."""
    saved: dict = {}
    for event in body["events"]:
        if event["tool"] == "prepare_support_ticket" and event["ok"]:
            saved.update(event["data"].get("saved") or event["data"].get("summary") or {})
    return saved


def _check_voice_ticket_turn(index: int, body: dict) -> None:
    """Facts the server records, whatever the wording (see "voice ticket conversational")."""
    reply = body["reply"].lower()
    turn_tools = [e["tool"] for e in body["events"]]
    assert reply.count("?") <= 1, f"turn {index + 1}: more than one question"
    assert "create_support_ticket" not in turn_tools or index == 8, f"turn {index + 1}: tried to create too early"
    if index == 2:
        assert _saved(body).get("student_name") == "Priya Sharma", f"the name given in two parts: {_saved(body)}"
        assert "full name" not in reply, "asked for the full name again"
    if index == 3:
        assert _saved(body).get("email") == "priya.sharma@gmail.com", f"spoken email: {_saved(body)}"
    if index == 4:  # "placement" alone is ambiguous: asked, not guessed
        assert "category" not in _saved(body), f"guessed a category: {_saved(body)}"
        assert "registration" in reply and "eligibility" in reply, "should ask which kind of placement issue"
    if index == 5:  # another topic: answered, and the ticket is left alone
        assert "search_faqs" in turn_tools, f"expected the FAQ search, got {turn_tools or 'no tool'}"
        assert "prepare_support_ticket" not in turn_tools
    if index == 6:  # coming back: no repeated questions about details already given
        assert "your name" not in reply and "your email" not in reply, "asked again for saved details"
    if index == 7:
        pending = body["pending_ticket"] or {}
        assert (pending.get("student_name"), pending.get("email"), pending.get("category")) == (
            "Priya Sharma", "priya.sharma@gmail.com", "placement_registration"), f"summary: {pending}"
