from fastapi.testclient import TestClient

from app.core.errors import AppError
from app.main import create_app
from tests.conftest import make_settings


def test_index_served_at_root(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "CampusConnect" in response.text
    assert 'src="/static/js/app.js"' in response.text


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
