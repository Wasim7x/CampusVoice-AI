"""Optional LIVE check against the real LLM configured in .env. Skipped by default.

Run (PowerShell):
    $env:RUN_LIVE_LLM = "1"; .venv\\Scripts\\python -m pytest tests/test_live_llm.py -s; Remove-Item Env:RUN_LIVE_LLM

It prints every conversation so you can read the replies yourself. Automatic assertions are kept
to things that must hold no matter how the model words its answer, such as never inventing a
ticket ID. Model output varies, so read the transcript; the asserts don't judge wording.
Each scenario is a few API calls (about 10 in total), well within free-tier limits.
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
}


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
    for index, message in enumerate(SCENARIOS[name]):
        response = live_client.post("/api/chat", json={"session_id": f"live-{abs(hash(name))}", "message": message})
        print(f"STUDENT: {message}")
        assert response.status_code == 200, response.text
        body = response.json()
        print(f"AGENT ({body['language']}): {body['reply']}")

        assert body["source"] == "agent"
        assert body["reply"].strip()
        assert not FAKE_TICKET_ID.search(body["reply"]), "agent invented a ticket ID"
        if name == "hindi":
            assert DEVANAGARI.search(body["reply"]), "Hindi question should get a Devanagari reply"
