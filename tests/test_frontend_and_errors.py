import re

from fastapi.testclient import TestClient

from app.core.errors import AppError
from app.main import create_app
from tests.conftest import make_settings


def test_index_served_at_root(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "CampusConnect" in response.text
    assert re.search(r'src="/static/v-[0-9a-f]{12}/js/app\.js"', response.text)  # versioned: see main.py


def test_static_assets_have_correct_types(client):
    # Browsers refuse ES modules served as text/plain, which is a real risk on Windows.
    js = client.get("/static/js/app.js")
    assert js.status_code == 200
    assert "javascript" in js.headers["content-type"]

    assert "javascript" in client.get("/static/js/api.js").headers["content-type"]
    assert client.get("/static/css/style.css").headers["content-type"].startswith("text/css")
    assert client.get("/static/favicon.svg").headers["content-type"].startswith("image/svg+xml")


def test_unknown_routes_return_json_404(client):
    for path in ["/api/does-not-exist", "/does-not-exist", "/static/missing.js"]:
        response = client.get(path)
        assert response.status_code == 404, path
        assert response.json() == {"error": {"code": "http_404", "message": "Not found."}}


def test_wrong_method_returns_json_405(client):
    response = client.get("/api/chat")
    assert response.status_code == 405
    assert response.json()["error"]["code"] == "http_405"


def test_app_error_and_unexpected_error_shapes():
    app = create_app(make_settings())

    @app.get("/api/_test/app-error")
    def raise_app_error():
        raise AppError("Ticket not found.", code="ticket_not_found", status_code=404)

    @app.get("/api/_test/crash")
    def crash():
        raise RuntimeError("database password is hunter2")  # internal detail that must not leak

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/_test/app-error")
        assert response.status_code == 404
        assert response.json() == {"error": {"code": "ticket_not_found", "message": "Ticket not found."}}

        response = client.get("/api/_test/crash")
        assert response.status_code == 500
        assert response.json()["error"]["code"] == "internal_error"
        assert "hunter2" not in response.text


# ---------- Mira (voice-first UI) ----------

def test_index_has_mira_views_and_no_manual_language_dropdown(client):
    html = client.get("/").text
    assert "Mira" in html
    for view_id in ('id="welcome-view"', 'id="voice-view"', 'id="chat-view"'):
        assert view_id in html
    # The old required "Voice language" dropdown and header speak toggle were replaced by automatic
    # detection; only an optional override remains, defaulting to auto-detect.
    assert 'id="voice-lang"' not in html
    assert 'id="speak-toggle"' not in html
    assert '<option value="auto">' in html
    # One conversation log, shared by text chat and the voice transcript.
    assert html.count('id="chat-log"') == 1


def test_voice_modules_are_served_as_javascript(client):
    for module in ("conversation.js", "mic-monitor.js", "stt.js", "tts.js"):
        response = client.get(f"/static/js/{module}")
        assert response.status_code == 200, module
        assert "javascript" in response.headers["content-type"], module
