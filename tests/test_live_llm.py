"""Optional LIVE check against the real LLM configured in .env. Skipped by default.

Run (PowerShell):
    $env:RUN_LIVE_LLM = "1"; .venv\\Scripts\\python -m pytest tests/test_live_llm.py -s; Remove-Item Env:RUN_LIVE_LLM

It prints every conversation so you can read the replies yourself. Automatic assertions are kept
to things that must hold no matter how the model words its answer, such as never inventing a
ticket ID, skipping the placement search tool, or creating a ticket the student declined. Model
output varies, so read the transcript; the asserts don't judge wording. The whole run is about 65
API calls over 34 turns. To run only the Mira (voice-first) scenarios, about 12 calls, add -k mira.

Free tiers are rate-limited (Groq's free plan: about 10 requests a minute and 100 a day), so the run
pauses LIVE_LLM_PAUSE_SECONDS (default 20) between turns, and if the provider still answers "rate
limited" it waits a minute and sends the same message again (at most twice), printing a note each
time. A failed turn is never saved, so resending is exactly what a student would do. With the
default pause the run takes about 10 minutes; set LIVE_LLM_PAUSE_SECONDS=0 on a paid plan.
"""

import os
import re
import time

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
}

# Scenarios sent as spoken messages.
VOICE_SCENARIOS = {"mira voice ticket hinglish"}

# The language each turn must be answered in (the detector decides it; the reply's script shows
# whether the model followed): hi = Devanagari, en/hinglish = Roman letters.
EXPECTED_LANGUAGES = {
    "mira language switch": ["en", "hi", "hi", "en"],
    "mira voice ticket hinglish": ["hinglish", "hinglish"],
}

# Scenarios that must create a ticket on their last turn (after an explicit yes), and not before.
MUST_CREATE_AT_END = {"mira voice ticket hinglish"}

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
    settings = settings.model_copy(update={"database_url": "sqlite://"})  # never touch the real DB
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
