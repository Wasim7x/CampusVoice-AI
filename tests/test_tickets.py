"""Stage 2: ticket system tests (API + service). The 7 required cases are marked [REQUIRED n]."""

import logging
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.core.privacy import mask_email
from app.main import create_app
from app.models.ticket import Ticket, utcnow
from app.schemas.ticket import TICKET_ID_PATTERN
from app.services import ticket_service
from app.services.ticket_service import generate_ticket_id, normalize_ticket_id
from tests.conftest import make_settings

VALID = {
    "student_name": "Demo Student",
    "email": "demo.student@example.com",
    "category": "placement_registration",
    "description": "The placement registration page shows an error when I submit the form.",
}


def payload(**changes):
    data = dict(VALID)
    data.update(changes)
    return {k: v for k, v in data.items() if v is not ...}  # `...` means "omit this field"


def error_fields(response):
    return {d["field"] for d in response.json()["error"].get("details", [])}


# ---------- creation ----------

def test_create_valid_ticket(client):  # [REQUIRED 1]
    response = client.post("/api/tickets", json=payload())
    assert response.status_code == 201
    body = response.json()
    assert TICKET_ID_PATTERN.match(body["ticket_id"])
    assert body["status"] == "open"
    assert body["category"] == "placement_registration"
    assert body["student_name"] == "Demo Student"
    assert body["email_masked"] == "de***@example.com"
    assert body["duplicate"] is False
    assert "demo ticket" in body["notice"]
    assert body["created_at"].endswith("Z")  # timestamps are explicitly UTC
    assert "demo.student@example.com" not in response.text  # full email is not echoed back


def test_input_is_cleaned(client):
    body = client.post(
        "/api/tickets",
        json=payload(student_name="  Demo    Student ", email="Demo.Student@EXAMPLE.com", description="  " + VALID["description"] + "  "),
    ).json()
    assert body["student_name"] == "Demo Student"
    assert body["description"] == VALID["description"]
    assert body["email_masked"] == "de***@example.com"


def test_missing_name(client):  # [REQUIRED 2]
    response = client.post("/api/tickets", json=payload(student_name=...))
    assert response.status_code == 422
    assert error_fields(response) == {"student_name"}


@pytest.mark.parametrize("name", ["", "   ", "A", "12345", "x" * 101])
def test_invalid_names(client, name):
    response = client.post("/api/tickets", json=payload(student_name=name))
    assert response.status_code == 422
    assert error_fields(response) == {"student_name"}


def test_hindi_name_accepted(client):
    response = client.post("/api/tickets", json=payload(student_name="वसीम अहमद"))
    assert response.status_code == 201


@pytest.mark.parametrize("email", ["not-an-email", "student@", "@example.com", "a@b", "student@college.test", "", "a b@example.com"])
def test_invalid_email(client, email):  # [REQUIRED 3]
    response = client.post("/api/tickets", json=payload(email=email))
    assert response.status_code == 422
    assert error_fields(response) == {"email"}
    if len(email) > 3:
        assert email not in response.text  # submitted value is not echoed
    if email:
        assert response.json()["error"]["message"].startswith("Please enter a valid email address.")


@pytest.mark.parametrize("description", ["", "     ", "help", "x" * 1001])
def test_empty_or_bad_description(client, description):  # [REQUIRED 4]
    response = client.post("/api/tickets", json=payload(description=description))
    assert response.status_code == 422
    assert error_fields(response) == {"description"}


def test_empty_submission(client):
    response = client.post("/api/tickets", json={})
    assert response.status_code == 422
    assert error_fields(response) == {"student_name", "email", "category", "description"}


def test_invalid_category(client):
    response = client.post("/api/tickets", json=payload(category="hostel_food"))
    assert response.status_code == 422
    assert error_fields(response) == {"category"}


def test_client_cannot_set_server_fields(client):
    response = client.post("/api/tickets", json=payload(status="resolved", ticket_id="CC-AAAAAA"))
    assert response.status_code == 422
    assert error_fields(response) == {"status", "ticket_id"}


# ---------- lookup ----------

def test_lookup_ticket(client):  # [REQUIRED 5]
    created = client.post("/api/tickets", json=payload()).json()
    response = client.get(f"/api/tickets/{created['ticket_id']}")
    assert response.status_code == 200
    body = response.json()
    assert body["ticket_id"] == created["ticket_id"]
    assert body["status"] == "open"
    assert body["description"] == VALID["description"]
    assert body["email_masked"] == "de***@example.com"
    assert "student_name" not in body  # unauthenticated lookup reveals less
    assert "demo.student@example.com" not in response.text


def test_lookup_accepts_spoken_or_typed_variants(client):
    ticket_id = client.post("/api/tickets", json=payload()).json()["ticket_id"]
    suffix = ticket_id[3:]
    for variant in [ticket_id.lower(), f"CC{suffix}", f"cc {suffix.lower()}", f" {ticket_id} "]:
        response = client.get(f"/api/tickets/{variant}")
        assert response.status_code == 200, variant
        assert response.json()["ticket_id"] == ticket_id


@pytest.mark.parametrize("bad_id", ["hello", "CC-123", "CC-ABCDEFG", "XX-ABCDEF", "CC-ABCDE0", "CC-ABCDE1"])
def test_invalid_ticket_id_format(client, bad_id):  # [REQUIRED 6a]
    response = client.get(f"/api/tickets/{bad_id}")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_ticket_id"


def test_unknown_ticket_id(client):  # [REQUIRED 6b]
    response = client.get("/api/tickets/CC-ZZZZZZ")
    assert response.status_code == 404
    assert response.json()["error"] == {"code": "ticket_not_found", "message": "No ticket found with ID CC-ZZZZZZ."}


# ---------- persistence ----------

def test_ticket_persists_after_restart(tmp_path):  # [REQUIRED 7]
    settings = make_settings(database_url=f"sqlite:///{(tmp_path / 'tickets.db').as_posix()}")

    with TestClient(create_app(settings)) as first_run:
        ticket_id = first_run.post("/api/tickets", json=payload()).json()["ticket_id"]

    # A brand-new app instance with a new engine = a server restart.
    with TestClient(create_app(settings)) as second_run:
        response = second_run.get(f"/api/tickets/{ticket_id}")
    assert response.status_code == 200
    assert response.json()["ticket_id"] == ticket_id
    assert (tmp_path / "tickets.db").exists()


def test_database_folder_is_created(tmp_path):
    db_file = tmp_path / "nested" / "folder" / "campusconnect.db"
    with TestClient(create_app(make_settings(database_url=f"sqlite:///{db_file.as_posix()}"))) as c:
        assert c.post("/api/tickets", json=payload()).status_code == 201
    assert db_file.exists()


# ---------- duplicates ----------

def test_duplicate_request_returns_existing_ticket(client):
    first = client.post("/api/tickets", json=payload())
    # Same email (different case) and same description (different spacing/punctuation).
    second = client.post(
        "/api/tickets",
        json=payload(email="DEMO.STUDENT@example.com", description=VALID["description"].upper().rstrip(".") + "  !"),
    )
    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["duplicate"] is True
    assert second.json()["ticket_id"] == first.json()["ticket_id"]


def test_different_issue_is_not_a_duplicate(client):
    first = client.post("/api/tickets", json=payload()).json()
    second = client.post("/api/tickets", json=payload(description="I did not receive the placement test link by email.")).json()
    assert second["duplicate"] is False
    assert second["ticket_id"] != first["ticket_id"]


def test_same_issue_after_window_creates_new_ticket(client):
    first_id = client.post("/api/tickets", json=payload()).json()["ticket_id"]
    # Move the first ticket's creation time back beyond the duplicate window.
    with client.app.state.session_factory() as db:
        ticket = db.query(Ticket).filter_by(ticket_id=first_id).one()
        ticket.created_at = utcnow() - ticket_service.DUPLICATE_WINDOW - timedelta(minutes=1)
        db.commit()
    second = client.post("/api/tickets", json=payload())
    assert second.status_code == 201
    assert second.json()["ticket_id"] != first_id


# ---------- robustness ----------

def test_ticket_id_collision_is_retried(client, monkeypatch):
    first_id = client.post("/api/tickets", json=payload()).json()["ticket_id"]
    ids = iter([first_id, first_id, "CC-NEWKD2"])  # two collisions, then a fresh ID
    monkeypatch.setattr(ticket_service, "generate_ticket_id", lambda: next(ids))
    response = client.post("/api/tickets", json=payload(description="Another, different issue with my login."))
    assert response.status_code == 201
    assert response.json()["ticket_id"] == "CC-NEWKD2"


def test_database_error_returns_friendly_503(client, monkeypatch):
    def broken_commit(self):
        raise OperationalError("INSERT ...", {}, Exception("disk I/O error"))

    monkeypatch.setattr("sqlalchemy.orm.Session.commit", broken_commit)
    response = client.post("/api/tickets", json=payload())
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "ticket_storage_error"
    assert "disk I/O" not in response.text


def test_allowed_email_domains_enforced():
    settings = make_settings(allowed_email_domains="college.edu")
    with TestClient(create_app(settings)) as c:
        rejected = c.post("/api/tickets", json=payload(email="someone@gmail.com"))
        accepted = c.post("/api/tickets", json=payload(email="someone@student.college.edu"))
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "email_domain_not_allowed"
    assert accepted.status_code == 201


def test_logs_contain_no_personal_data(client, caplog):
    with caplog.at_level(logging.DEBUG):
        ticket_id = client.post("/api/tickets", json=payload()).json()["ticket_id"]
        client.post("/api/tickets", json=payload())  # duplicate path also logs
    log_text = caplog.text
    assert ticket_id in log_text
    for personal in ["demo.student@example.com", "Demo Student", "registration page shows an error"]:
        assert personal not in log_text


# ---------- unit helpers ----------

def test_generated_ids_are_valid_and_unambiguous():
    ids = {generate_ticket_id() for _ in range(2000)}
    assert len(ids) == 2000  # no repeats in a small sample
    for tid in ids:
        assert TICKET_ID_PATTERN.match(tid)
        assert not re.search(r"[01OI]", tid[3:])


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("CC-7K4M2Q", "CC-7K4M2Q"), ("cc-7k4m2q", "CC-7K4M2Q"), ("CC 7K4M2Q", "CC-7K4M2Q"),
     ("cc7k4m2q", "CC-7K4M2Q"), ("C C - 7 K 4 M 2 Q", "CC-7K4M2Q"), ("7K4M2Q", None), ("", None), ("CC-7K4M2", None)],
)
def test_normalize_ticket_id(raw, expected):
    assert normalize_ticket_id(raw) == expected


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("Registration page error.", "registration   PAGE error !", True),
        ("Login fails, please help", "login fails please help", True),
        ("रजिस्ट्रेशन पेज पर एरर आ रहा है।", "रजिस्ट्रेशन पेज पर एरर आ रहा है", True),
        ("रजिस्ट्रेशन पेज पर एरर", "रजिस्ट्रेशन पेज पर एरर आ रहा है", False),
        ("Registration page error", "Payment page error", False),
    ],
)
def test_duplicate_normalization(a, b, same):
    normalize = ticket_service._normalize_description
    assert (normalize(a) == normalize(b)) is same


@pytest.mark.parametrize(
    ("email", "masked"),
    [("wasim@example.com", "wa***@example.com"), ("ab@x.com", "a***@x.com"), ("a@x.com", "a***@x.com"), ("bad", "***")],
)
def test_mask_email(email, masked):
    assert mask_email(email) == masked
