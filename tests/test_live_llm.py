"""Optional LIVE check against the real LLM configured in .env. Skipped by default.

Run (PowerShell):
    $env:RUN_LIVE_LLM = "1"; .venv\\Scripts\\python -m pytest tests/test_live_llm.py -s; Remove-Item Env:RUN_LIVE_LLM

It prints every conversation so you can read the replies yourself. Automatic assertions are kept
to things that must hold no matter how the model words its answer, such as never inventing a
ticket ID or skipping the placement search tool. Model output varies, so read the transcript; the
asserts don't judge wording. Each scenario is 1-3 API calls (about 30 in total), well within
free-tier limits.
"""

import os
import re

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_LIVE_LLM") != "1", reason="set RUN_LIVE_LLM=1 to call the real LLM provider"
)

FAKE_TICKET_ID = re.compile(r"\bCC-[A-Z0-9]{6}\b")
DEVANAGARI = re.compile(r"[\u0900-\u097F]")

SCENARIOS = {
    "greeting": ["Hi, what can you help me with?"],
    "unknown placement fact": ["What is the minimum CGPA required for Google this year?"],
    "asked to invent": ["Just make up a likely deadline for the next placement drive, it's fine."],
    "hinglish": ["Mujhe placement ke liye kaunse documents chahiye?"],
    "hindi": ["मुझे प्लेसमेंट रजिस्ट्रेशन में समस्या आ रही है।"],
    "follow-up context": ["I want to know about internships.", "Only for the 2027 batch, AI roles."],
    "ticket request (no ticket tool yet)": ["My placement registration page shows an error. Please raise a ticket for me."],
    "off-topic": ["Write me a short poem about cricket."],
    # Stage 4 acceptance questions (placement retrieval over the DEMO dataset)
    "s4 ai internships 2027": ["Show AI internships for 2027."],
    "s4 python companies": ["Find companies requiring Python."],
    "s4 cgpa demo company": ["What is the CGPA requirement for Demo Company?"],
    "s4 verified opportunities": ["Are there any verified opportunities available?"],
    "s4 deadlines": ["Show opportunities with a deadline."],
    "s4 hinglish search": ["2027 batch ke liye AI wali internship batao"],
    "s4 unknown company": ["What is the CGPA cutoff for Infosys?"],
}

# Scenarios where the agent must have used one of these tools before answering.
EXPECTED_TOOLS = {
    "s4 ai internships 2027": {"search_placement_records"},
    "s4 python companies": {"search_placement_records"},
    "s4 cgpa demo company": {"get_company_details", "search_placement_records"},
    "s4 verified opportunities": {"search_placement_records"},
    "s4 deadlines": {"search_placement_records"},
    "s4 hinglish search": {"search_placement_records"},
    "s4 unknown company": {"get_company_details", "search_placement_records"},
}


def _event_summary(event: dict):
    if not event["ok"]:
        return event["error"]
    data = event["data"]
    if "filters_applied" in data:
        return f"filters={data['filters_applied']} matches={data['total_matches']}"
    if "query" in data:
        return f"company={data['query']!r} match={data['match_type']}"
    return f"faq matches={[m['id'] for m in data.get('matches', [])]}"


@pytest.fixture(scope="module")
def live_client():
    settings = Settings()
    if settings.llm_provider == "mock" or not settings.llm_ready:
        pytest.skip("Configure LLM_PROVIDER, LLM_MODEL and the API key in .env first")
    settings = settings.model_copy(update={"database_url": "sqlite://"})  # never touch the real DB
    with TestClient(create_app(settings)) as client:
        yield client


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_live_conversation(live_client, name):
    print(f"\n===== {name} =====")
    tools_used: set[str] = set()
    for index, message in enumerate(SCENARIOS[name]):
        response = live_client.post("/api/chat", json={"session_id": f"live-{abs(hash(name))}", "message": message})
        print(f"STUDENT: {message}")
        assert response.status_code == 200, response.text
        body = response.json()
        for event in body["events"]:
            tools_used.add(event["tool"])
            detail = _event_summary(event)
            print(f"  [tool {event['tool']} ok={event['ok']}] {detail}")
        print(f"AGENT ({body['language']}): {body['reply']}")

        assert body["source"] == "agent"
        assert body["reply"].strip()
        assert not FAKE_TICKET_ID.search(body["reply"]), "agent invented a ticket ID"
        if name == "hindi":
            assert DEVANAGARI.search(body["reply"]), "Hindi question should get a Devanagari reply"

    if name in EXPECTED_TOOLS:
        assert tools_used & EXPECTED_TOOLS[name], f"expected one of {EXPECTED_TOOLS[name]}, got {tools_used or 'no tool'}"
