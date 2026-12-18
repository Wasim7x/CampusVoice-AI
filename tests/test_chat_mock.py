SESSION = "test-session-0001"


def test_chat_returns_mock_reply(client):
    response = client.post("/api/chat", json={"session_id": SESSION, "message": "Hello"})
    assert response.status_code == 200
    body = response.json()
    assert body["session_id"] == SESSION
    assert body["source"] == "mock"
    assert body["reply"].startswith("[Mock mode]")


def test_mock_never_claims_ticket_created(client):
    body = client.post(
        "/api/chat", json={"session_id": SESSION, "message": "Please raise a ticket for my issue"}
    ).json()
    assert "no ticket has been created" in body["reply"]


def test_mock_gives_no_placement_facts(client):
    body = client.post(
        "/api/chat", json={"session_id": SESSION, "message": "Any AI internships for 2027 batch?"}
    ).json()
    assert "No AI model is configured" in body["reply"]
    assert "won't guess" in body["reply"]
    assert "2027" not in body["reply"]


def test_empty_and_whitespace_messages_rejected(client):
    for message in ["", "   ", "\n\t"]:
        response = client.post("/api/chat", json={"session_id": SESSION, "message": message})
        assert response.status_code == 422
        error = response.json()["error"]
        assert error["code"] == "validation_error"
        assert error["message"] == "Message cannot be empty."


def test_too_long_message_rejected_without_echoing_input(client):
    long_message = "my email is student@example.com " * 50  # > 1000 chars
    response = client.post("/api/chat", json={"session_id": SESSION, "message": long_message})
    assert response.status_code == 422
    assert "too long" in response.json()["error"]["message"]
    assert "student@example.com" not in response.text  # submitted values are never echoed back


def test_invalid_session_id_rejected(client):
    for session_id in ["short", "has spaces in it", "<script>alert(1)</script>"]:
        response = client.post("/api/chat", json={"session_id": session_id, "message": "Hi"})
        assert response.status_code == 422
        assert response.json()["error"]["details"][0]["field"] == "session_id"


def test_missing_fields_and_bad_json(client):
    response = client.post("/api/chat", json={})
    assert response.status_code == 422
    fields = {d["field"] for d in response.json()["error"]["details"]}
    assert fields == {"session_id", "message"}

    response = client.post("/api/chat", content="not json", headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_non_string_message_rejected(client):
    response = client.post("/api/chat", json={"session_id": SESSION, "message": 12345})
    assert response.status_code == 422
