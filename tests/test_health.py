from fastapi.testclient import TestClient

from app import __version__
from app.main import create_app
from tests.conftest import make_settings


def test_health_ok(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["app"] == "CampusConnect"
    assert body["version"] == __version__
    assert body["database"] == {"ready": True}
    assert body["llm"] == {"provider": "mock", "model": "", "ready": True}
    assert body["stt"] == {"provider": "browser", "ready": True}
    assert body["limits"] == {"max_message_chars": 1000, "max_recording_seconds": 60}
    assert body["warnings"] == []


def test_health_never_exposes_api_keys():
    secret = "gsk_TEST_SECRET_should_never_leak_123"
    settings = make_settings(llm_provider="groq", llm_model="test-model", groq_api_key=secret)
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    assert secret not in response.text
    assert response.json()["llm"]["ready"] is True


def test_health_warns_when_provider_key_missing():
    settings = make_settings(llm_provider="gemini", llm_model="")
    with TestClient(create_app(settings)) as client:
        body = client.get("/api/health").json()
    assert body["llm"]["ready"] is False
    assert any("GEMINI_API_KEY" in w for w in body["warnings"])
    assert any("LLM_MODEL" in w for w in body["warnings"])
