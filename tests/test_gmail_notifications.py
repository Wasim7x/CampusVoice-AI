"""Pass 6, Stage 3: Gmail notification emails after a ticket is saved, and connecting Gmail.

Google is replaced by an in-memory fake (its token endpoint and Gmail's send endpoint, through
httpx's MockTransport): the app's real Gmail client, OAuth code, templates, notification records,
ticket service, API and agent run unchanged. No real email is sent by these tests; a real Gmail
account is checked by hand (README, "Gmail notifications").

What is guaranteed:
  1. A new ticket (form, conversation or API) sends a confirmation to the student and a notification
     to the administrator, with the fields the brief lists. "sent" only with Gmail's message ID.
  2. Email never makes ticket creation fail: Gmail off, no admin address, bad credentials, Gmail
     errors and timeouts all become statuses, and the ticket exists.
  3. No duplicates: a repeated request sends only what certainly was not sent; a timeout's email is
     never sent again; an email being sent by another request is left alone.
  4. Connecting Gmail: OAuth 2.0 code flow with PKCE (S256) and a single-use state; the refresh
     token is saved in the app's settings file (not .env) and used at once; localhost only.
  5. No key, secret, token or authorization code in any response or log line.
"""

import base64
import email
import hashlib
import json
import logging
import os
import sys
from datetime import date
from email import policy
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from app.core.logging import RedactOAuthCode
from app.core.saved_config import SavedConfig
from app.database.session import init_db
from app.main import create_app
from app.models.notification import TicketNotification
from app.models.ticket import Ticket
from app.schemas.ticket import TicketCreate
from app.services import email_templates
from app.services.gmail import (
    SEND_SCOPE,
    SEND_URL,
    TOKEN_URL,
    GmailError,
    resolve_gmail_setup,
)
from app.services.llm.base import LLMResponse, ToolCall
from app.services.notifications import ADMIN, STUDENT, EmailOutcome, TicketEmails
from app.services.ticket_service import TicketService
from tests.conftest import make_settings
from tests.fakes import ScriptedLLM

CLIENT_ID, CLIENT_SECRET, ENV_TOKEN = "client-1.apps.googleusercontent.com", "client-secret-1", "refresh-from-env-1"
ACCOUNT = "mira.office@gmail.com"
ADMIN_EMAIL = "admin.office@example.com"
FORM = {
    "student_name": "Priya Sharma",
    "email": "Priya.Sharma@Example.com",
    "category": "documents",
    "description": "My marksheet upload keeps failing on the portal.",
}
LOCAL = ("127.0.0.1", 50000)


class FakeGoogle:
    """Google's token endpoint and Gmail's send endpoint, in memory."""

    def __init__(self) -> None:
        self.valid_refresh_tokens = {ENV_TOKEN}
        self.access_tokens: set[str] = set()
        self.refresh_count = 0
        self.refresh_error: tuple[int, str] | None = None  # e.g. (400, "invalid_grant")
        self.codes: dict[str, str] = {}  # authorization code -> the PKCE challenge it was issued for
        self.granted_scope = f"openid {SEND_SCOPE} https://www.googleapis.com/auth/userinfo.email"
        self.send_failures: list[httpx.Response | Exception | None] = []  # in order; None = deliver it
        self.sent: list[email.message.EmailMessage] = []
        self.issued_secrets: list[str] = []  # every token handed out, to check nothing leaks
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url).split("?")[0]
        if url == TOKEN_URL:
            return self._token(parse_qs(request.content.decode()))
        if url == SEND_URL:
            return self._send(request)
        return httpx.Response(404)

    def _token(self, form: dict[str, list[str]]) -> httpx.Response:
        field = {k: v[0] for k, v in form.items()}
        if (field.get("client_id"), field.get("client_secret")) != (CLIENT_ID, CLIENT_SECRET):
            return httpx.Response(401, json={"error": "invalid_client", "error_description": "The OAuth client was not found."})
        if field["grant_type"] == "refresh_token":
            self.refresh_count += 1
            if self.refresh_error:
                status, code = self.refresh_error
                return httpx.Response(status, json={"error": code, "error_description": "Token has been expired or revoked."})
            if field["refresh_token"] not in self.valid_refresh_tokens:
                return httpx.Response(400, json={"error": "invalid_grant"})
            token = f"access-{self.refresh_count}-token"
            self.access_tokens.add(token)
            self.issued_secrets.append(token)
            return httpx.Response(200, json={"access_token": token, "expires_in": 3599, "token_type": "Bearer",
                                             "scope": SEND_SCOPE})
        # authorization_code: the PKCE verifier must hash to the challenge the code was issued for
        challenge = self.codes.pop(field.get("code", ""), None)
        verifier = field.get("code_verifier", "")
        hashed = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        if challenge is None or hashed != challenge:
            return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Bad Request"})
        refresh = "refresh-from-consent-1"
        self.valid_refresh_tokens.add(refresh)
        self.issued_secrets.append(refresh)
        claims = base64.urlsafe_b64encode(json.dumps({"email": ACCOUNT, "email_verified": True}).encode()).rstrip(b"=").decode()
        return httpx.Response(200, json={"access_token": "access-consent-token", "refresh_token": refresh,
                                         "expires_in": 3599, "scope": self.granted_scope,
                                         "id_token": f"eyJhbGciOiJSUzI1NiJ9.{claims}.signature"})

    def _send(self, request: httpx.Request) -> httpx.Response:
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if token not in self.access_tokens:
            return httpx.Response(401, json={"error": {"code": 401, "message": "Invalid Credentials"}})
        failure = self.send_failures.pop(0) if self.send_failures else None
        if isinstance(failure, Exception):
            raise failure
        if failure is not None:
            return failure
        raw = json.loads(request.content)["raw"]
        self.sent.append(email.message_from_bytes(base64.urlsafe_b64decode(raw), policy=policy.default))
        return httpx.Response(200, json={"id": f"18c{len(self.sent):05d}abc", "threadId": "t1", "labelIds": ["SENT"]})


@pytest.fixture
def google():
    return FakeGoogle()


def build_app(tmp_path, google, **overrides):
    values = {"gmail_client_id": CLIENT_ID, "gmail_client_secret": CLIENT_SECRET,
              "gmail_refresh_token": ENV_TOKEN, "admin_email": ADMIN_EMAIL,
              "saved_config_file": tmp_path / "instance" / "campusconnect.json"}
    values.update(overrides)
    app = create_app(make_settings(**values))
    app.state.gmail.transport = google.transport
    app.state.gmail.reload()
    init_db(app.state.engine)
    app.state.placements.today = lambda: date(2026, 12, 21)
    return app


@pytest.fixture
def app(tmp_path, google):
    return build_app(tmp_path, google)


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


def create(client, **changes):
    return client.post("/api/tickets", json={**FORM, **changes})


def rows(app, ticket_id):
    with app.state.session_factory() as db:
        return {r.kind: r for r in db.scalars(select(TicketNotification).where(TicketNotification.ticket_id == ticket_id))}


def body_text(message) -> str:
    return message.get_body(preferencelist=("plain",)).get_content()


def html_text(message) -> str:
    return message.get_body(preferencelist=("html",)).get_content()


# ---------- 1. the two emails ----------

def test_a_new_ticket_sends_the_student_confirmation_and_the_admin_notification(app, client, google):
    response = create(client)
    assert response.status_code == 201
    body = response.json()
    assert (body["user_email_status"], body["admin_email_status"]) == ("sent", "sent")
    assert body["email_note"] == ("A confirmation email was sent to pr***@example.com. "
                                  "The CampusConnect administrator was notified.")
    student, admin = google.sent
    ticket_id = body["ticket_id"]

    assert student["Subject"] == "CampusConnect — Support Ticket Confirmation"
    assert student["To"] == "Priya Sharma <priya.sharma@example.com>"
    assert student["Reply-To"] == ADMIN_EMAIL  # the student's reply reaches the administrator
    text = body_text(student)
    for expected in ("Hello Priya Sharma,", "Your support ticket has been created.", f"Ticket ID:  {ticket_id}",
                     "Category:   Documents", "Status:     Open", "Created:    ", " UTC", FORM["description"]):
        assert expected in text, expected

    assert admin["Subject"] == f"CampusConnect — New Support Ticket {ticket_id}"
    assert admin["To"] == ADMIN_EMAIL
    assert admin["Reply-To"] == "priya.sharma@example.com"  # the administrator can answer the student
    text = body_text(admin)
    for expected in ("New support ticket", f"Ticket ID:  {ticket_id}", "Name:       Priya Sharma",
                     "Email:      priya.sharma@example.com", "Category:   Documents",
                     "Raised via: the API", FORM["description"]):
        assert expected in text, expected

    recorded = rows(app, ticket_id)
    assert {k: (r.status, r.attempts) for k, r in recorded.items()} == {STUDENT: ("sent", 1), ADMIN: ("sent", 1)}
    assert recorded[STUDENT].gmail_message_id == "18c00001abc" and recorded[STUDENT].recipient_masked == "pr***@example.com"


def test_the_creation_time_in_the_email_is_the_ticket_s_own(app, client, google):
    body = create(client).json()
    with app.state.session_factory() as db:
        ticket = db.scalars(select(Ticket).where(Ticket.ticket_id == body["ticket_id"])).one()
    expected = email_templates.created_text(ticket.created_at)
    assert expected.endswith(" UTC") and expected in body_text(google.sent[0]) and expected in body_text(google.sent[1])


def test_the_html_copy_shows_what_the_student_typed_as_text(app, client, google):
    create(client, description="The portal shows <script>alert(1)</script> & then logs me out.")
    for message in google.sent:
        html = html_text(message)
        assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; then" in html and "<script>" not in html


def test_the_administrator_gets_the_complete_description(app, client, google):
    long_description = "The registration page fails. " * 34  # close to the 1000-character limit
    create(client, description=long_description.strip())
    assert long_description.strip() in body_text(google.sent[1])


def test_a_ticket_from_the_conversation_sends_the_same_emails(app, google):
    llm = ScriptedLLM(
        LLMResponse(content=None, tool_calls=[ToolCall(id="c1", name="prepare_support_ticket", arguments=json.dumps(FORM))]),
        "Priya Sharma, documents... Would you like me to create this support ticket?",
        LLMResponse(content=None, tool_calls=[ToolCall(id="c2", name="create_support_ticket", arguments="{}")]),
        lambda messages: "Done! Your ticket is created.",
    )
    app.state.llm = llm
    with TestClient(app) as client:
        client.post("/api/chat", json={"session_id": "gmail-chat-session-1", "message": "raise a ticket with all my details"})
        reply = client.post("/api/chat", json={"session_id": "gmail-chat-session-1", "message": "yes"}).json()
    event = next(e for e in reply["events"] if e["tool"] == "create_support_ticket")
    assert (event["data"]["user_email_status"], event["data"]["admin_email_status"]) == ("sent", "sent")
    # The model is told in words, and only what Gmail confirmed.
    shown = json.loads([m for m in llm.calls[3]["messages"] if m.role == "tool"][-1].content)["data"]
    assert shown["email_note"].startswith("A confirmation email was sent to pr***@example.com.")
    assert "user_email_status" not in shown
    # Live, the model left the email out; it is now told to say it (and only this turn keeps the step).
    assert shown["next_step"] == ("Give the ticket ID exactly, then say what email_note says, in the student's "
                                  "language. Say nothing else about emails, and never promise a reply.")
    kept = [m for m in app.state.sessions.get_or_create("gmail-chat-session-1").history if m.role == "tool"][-1]
    assert "email_note" in kept.content and "next_step" not in kept.content
    student, admin = google.sent
    assert student["Subject"] == "CampusConnect — Support Ticket Confirmation"
    assert "Raised via: a conversation with Mira" in body_text(admin)


# ---------- 2. email never stops a ticket ----------

def test_without_gmail_the_ticket_is_created_and_the_emails_are_not_configured(tmp_path, google):
    app = build_app(tmp_path, google, gmail_client_id="", gmail_client_secret=None, gmail_refresh_token=None, admin_email="")
    with TestClient(app) as client:
        response = create(client)
        recorded = rows(app, response.json()["ticket_id"])
    assert response.status_code == 201
    body = response.json()
    assert (body["user_email_status"], body["admin_email_status"]) == ("not_configured", "not_configured")
    assert body["email_note"] == ("No confirmation email was sent: email isn't set up in this app yet. "
                                  "The administrator was not notified by email.")
    assert {r.error for r in recorded.values()} == {"gmail_not_connected"}
    assert google.sent == [] and google.refresh_count == 0


def test_without_an_admin_address_only_the_student_is_emailed(tmp_path, google):
    app = build_app(tmp_path, google, admin_email="")
    with TestClient(app) as client:
        body = create(client).json()
        recorded = rows(app, body["ticket_id"])
    assert (body["user_email_status"], body["admin_email_status"]) == ("sent", "not_configured")
    assert recorded[ADMIN].error == "admin_email_missing"
    assert body["email_note"].endswith("The administrator was not notified by email.")
    assert len(google.sent) == 1


def test_an_invalid_admin_address_is_treated_as_missing(tmp_path, google):
    app = build_app(tmp_path, google, admin_email="admin-at-college")
    assert app.state.gmail.setup.admin_email is None
    assert "ADMIN_EMAIL is not a valid email address." in app.state.gmail.setup.problems


@pytest.mark.parametrize(("status", "code"), [(400, "invalid_grant"), (401, "invalid_client")])
def test_refused_gmail_credentials_fail_the_emails_but_not_the_ticket(tmp_path, google, status, code):
    google.refresh_error = (status, code)
    app = build_app(tmp_path, google)
    with TestClient(app) as client:
        response = create(client)
        assert client.get(f"/api/tickets/{response.json()['ticket_id']}").status_code == 200  # it exists
        recorded = rows(app, response.json()["ticket_id"])
    assert response.status_code == 201
    body = response.json()
    assert (body["user_email_status"], body["admin_email_status"]) == ("failed", "failed")
    assert {r.error for r in recorded.values()} == {"gmail_auth_failed"}
    assert body["email_note"].startswith("The confirmation email could not be sent.")


@pytest.mark.parametrize(("failure", "status", "code"), [
    (httpx.Response(400, json={"error": {"code": 400, "message": "Invalid To header"}}), "failed", "gmail_rejected"),
    (httpx.Response(403, json={"error": {"code": 403, "errors": [{"reason": "insufficientPermissions"}]}}), "failed", "gmail_auth_failed"),
    (httpx.Response(429, json={"error": {"code": 429}}), "failed", "gmail_rate_limited"),
    (httpx.Response(403, json={"error": {"code": 403, "errors": [{"reason": "dailyLimitExceeded"}]}}), "failed", "gmail_rate_limited"),
    (httpx.ConnectError("no route"), "failed", "gmail_unavailable"),
    (httpx.Response(503, json={"error": {"code": 503}}), "unconfirmed", "gmail_unavailable"),
    (httpx.ReadTimeout("slow"), "unconfirmed", "gmail_no_answer"),
    (httpx.Response(200, json={}), "unconfirmed", "gmail_bad_response"),
])
def test_gmail_errors_become_statuses_and_the_ticket_is_kept(app, client, google, failure, status, code):
    google.send_failures = [failure]
    response = create(client)
    assert response.status_code == 201
    body = response.json()
    assert (body["user_email_status"], body["admin_email_status"]) == (status, "sent")  # the admin's still went
    assert rows(app, body["ticket_id"])[STUDENT].error == code


def test_an_unexpected_error_while_building_an_email_is_contained(app, client, google, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("template bug")
    monkeypatch.setattr(email_templates, "student_confirmation", broken)
    body = create(client).json()
    assert body["user_email_status"] == "failed" and body["admin_email_status"] == "sent"
    assert rows(app, body["ticket_id"])[STUDENT].error == "notification_error"


def test_an_access_token_revoked_early_is_renewed_once(app, client, google):
    create(client, description="First ticket: my marksheet upload keeps failing.")
    google.access_tokens.clear()  # revoked at Google before it expired
    body = create(client, description="Second ticket: the eligibility page is blank.").json()
    assert (body["user_email_status"], body["admin_email_status"]) == ("sent", "sent")
    assert google.refresh_count == 2


def test_one_access_token_serves_many_emails_until_it_expires(app, client, google):
    now = [1000.0]
    app.state.gmail.client()._clock = lambda: now[0]
    create(client, description="First ticket: my marksheet upload keeps failing.")
    create(client, description="Second ticket: the eligibility page is blank.")
    assert google.refresh_count == 1 and len(google.sent) == 4
    now[0] += 3600  # past expires_in (3599 s, renewed a minute early)
    create(client, description="Third ticket: the portal logs me out.")
    assert google.refresh_count == 2


# ---------- 3. no duplicate emails ----------

def test_a_repeated_request_sends_no_second_email(app, client, google):
    first = create(client)
    again = create(client)
    assert again.status_code == 200 and again.json()["duplicate"] is True
    assert again.json()["ticket_id"] == first.json()["ticket_id"]
    assert (again.json()["user_email_status"], again.json()["admin_email_status"]) == ("sent", "sent")
    assert len(google.sent) == 2


def test_a_repeated_request_sends_only_the_email_that_failed(app, client, google):
    google.send_failures = [None, httpx.Response(400, json={})]  # the student's goes, the admin's is refused
    first = create(client).json()
    assert (first["user_email_status"], first["admin_email_status"]) == ("sent", "failed")
    again = create(client).json()
    assert (again["user_email_status"], again["admin_email_status"]) == ("sent", "sent")
    recorded = rows(app, first["ticket_id"])
    assert recorded[STUDENT].attempts == 1 and recorded[ADMIN].attempts == 2
    assert [m["To"] for m in google.sent] == ["Priya Sharma <priya.sharma@example.com>", ADMIN_EMAIL]


def test_an_email_that_may_have_been_sent_is_never_sent_again(app, client, google):
    google.send_failures = [httpx.ReadTimeout("slow")]
    first = create(client).json()
    assert first["user_email_status"] == "unconfirmed"
    again = create(client).json()
    assert again["user_email_status"] == "unconfirmed"
    assert [m["To"] for m in google.sent] == [ADMIN_EMAIL]  # the student's was not tried again
    assert "It isn't certain the confirmation email was sent" in again["email_note"]


def test_emails_not_configured_at_first_are_sent_on_a_repeated_request_once_gmail_is_set_up(tmp_path, google):
    app = build_app(tmp_path, google, gmail_refresh_token=None)
    with TestClient(app) as client:
        assert create(client).json()["user_email_status"] == "not_configured"
        app.state.gmail.settings = app.state.gmail.settings.model_copy(update={"gmail_refresh_token": SecretStr(ENV_TOKEN)})
        app.state.gmail.reload()
        again = create(client).json()
    assert (again["user_email_status"], again["admin_email_status"]) == ("sent", "sent")
    assert len(google.sent) == 2


def test_an_email_being_sent_by_another_request_is_left_alone(app, client, google):
    body = create(client).json()
    with app.state.session_factory() as db:
        ticket = db.scalars(select(Ticket).where(Ticket.ticket_id == body["ticket_id"])).one()
        row = db.scalars(select(TicketNotification).where(TicketNotification.ticket_id == ticket.ticket_id,
                                                          TicketNotification.kind == STUDENT)).one()
        row.status = "sending"
        db.commit()
    emails = app.state.notifications.ticket_created(ticket)
    assert emails.student == EmailOutcome("sending") and emails.admin.status == "sent"
    assert len(google.sent) == 2


# ---------- 4. the lookup shows the email statuses (no addresses) ----------

def test_the_lookup_says_what_happened_to_the_emails(app, client, google):
    google.send_failures = [httpx.Response(400, json={})]
    ticket_id = create(client).json()["ticket_id"]
    body = client.get(f"/api/tickets/{ticket_id}").json()
    assert (body["user_email_status"], body["admin_email_status"]) == ("failed", "sent")
    assert "priya.sharma" not in json.dumps(body) and ADMIN_EMAIL not in json.dumps(body)


def test_a_ticket_from_before_notifications_has_no_email_status(app, client):
    with app.state.session_factory() as db:  # no notifier: as tickets were created before Stage 3
        ticket = TicketService(db).create(TicketCreate(**FORM)).ticket
    body = client.get(f"/api/tickets/{ticket.ticket_id}").json()
    assert body["user_email_status"] is None and body["admin_email_status"] is None


def test_email_notes_in_words():
    sent, failed = EmailOutcome("sent"), EmailOutcome("failed", "gmail_rejected")
    assert TicketEmails(sent, sent).note("pr***@x.com") == (
        "A confirmation email was sent to pr***@x.com. The CampusConnect administrator was notified.")
    assert TicketEmails(failed, sent).note("pr***@x.com") == (
        "The confirmation email could not be sent. The CampusConnect administrator was notified.")


# ---------- 5. connecting Gmail ----------

def local_client(app):
    return TestClient(app, client=LOCAL, follow_redirects=False)


def start_consent(client, google):
    """Open /connect; play Google's part: the account agrees, and Google sends the browser back."""
    response = client.get("/api/config/gmail/connect")
    assert response.status_code == 302
    query = parse_qs(urlparse(response.headers["location"]).query)
    google.codes["4/0-one-time-code"] = query["code_challenge"][0]
    return query


def test_connect_sends_the_browser_to_google_with_pkce(tmp_path, google):
    app = build_app(tmp_path, google, gmail_refresh_token=None)
    with local_client(app) as client:
        response = client.get("/api/config/gmail/connect")
    location = urlparse(response.headers["location"])
    query = {k: v[0] for k, v in parse_qs(location.query).items()}
    assert f"{location.scheme}://{location.netloc}{location.path}" == "https://accounts.google.com/o/oauth2/v2/auth"
    assert query["client_id"] == CLIENT_ID and query["response_type"] == "code"
    assert query["redirect_uri"] == "http://localhost:8000/api/config/gmail/callback"
    assert query["scope"] == f"{SEND_SCOPE} openid email"
    assert (query["access_type"], query["prompt"], query["code_challenge_method"]) == ("offline", "consent", "S256")
    assert len(query["state"]) >= 40 and len(query["code_challenge"]) == 43
    assert CLIENT_SECRET not in response.headers["location"]
    assert response.headers["cache-control"] == "no-store" and response.headers["referrer-policy"] == "no-referrer"


def test_connecting_saves_the_refresh_token_in_the_app_settings_and_uses_it(tmp_path, google):
    app = build_app(tmp_path, google, gmail_refresh_token=None)
    assert app.state.gmail.client() is None
    with local_client(app) as client:
        query = start_consent(client, google)
        page = client.get("/api/config/gmail/callback", params={"state": query["state"][0], "code": "4/0-one-time-code"})
        assert page.status_code == 200
        assert "Gmail connected" in page.text and f"sent as {ACCOUNT}" in page.text
        status = client.get("/api/config/gmail/status").json()
        body = create(client).json()
    saved = SavedConfig(tmp_path / "instance" / "campusconnect.json").section("gmail")
    assert saved["refresh_token"] == "refresh-from-consent-1" and saved["account"] == ACCOUNT
    assert saved["token_client_id"] == CLIENT_ID
    assert status["ready"] and status["token_source"] == "saved" and status["account"] == ACCOUNT
    assert (body["user_email_status"], body["admin_email_status"]) == ("sent", "sent")
    assert google.sent[0]["From"] == f"CampusConnect <{ACCOUNT}>"
    for text in (page.text, json.dumps(status)):
        assert "refresh-from-consent-1" not in text and CLIENT_SECRET not in text


def test_a_callback_not_started_here_is_refused_and_a_state_works_once(tmp_path, google):
    app = build_app(tmp_path, google, gmail_refresh_token=None)
    with local_client(app) as client:
        forged = client.get("/api/config/gmail/callback", params={"state": "made-up", "code": "4/0-one-time-code"})
        query = start_consent(client, google)
        first = client.get("/api/config/gmail/callback", params={"state": query["state"][0], "code": "4/0-one-time-code"})
        replay = client.get("/api/config/gmail/callback", params={"state": query["state"][0], "code": "4/0-one-time-code"})
    assert forged.status_code == 400 and "not started here" in forged.text
    assert first.status_code == 200 and replay.status_code == 400


def test_a_code_without_the_matching_pkce_verifier_is_refused(tmp_path, google):
    app = build_app(tmp_path, google, gmail_refresh_token=None)
    with local_client(app) as client:
        query = start_consent(client, google)
        google.codes["4/0-one-time-code"] = "a-different-challenge"  # the code was issued for another sign-in
        page = client.get("/api/config/gmail/callback", params={"state": query["state"][0], "code": "4/0-one-time-code"})
    assert page.status_code == 400 and "Google did not accept the sign-in (invalid_grant)" in page.text
    assert not (tmp_path / "instance" / "campusconnect.json").exists()


def test_cancelling_at_google_saves_nothing(tmp_path, google):
    app = build_app(tmp_path, google, gmail_refresh_token=None)
    with local_client(app) as client:
        page = client.get("/api/config/gmail/callback", params={"error": "access_denied", "state": "x"})
    assert page.status_code == 400 and "you cancelled the sign-in" in page.text
    assert not (tmp_path / "instance" / "campusconnect.json").exists()


def test_without_the_send_permission_nothing_is_saved(tmp_path, google):
    google.granted_scope = "openid https://www.googleapis.com/auth/userinfo.email"  # the box was unticked
    app = build_app(tmp_path, google, gmail_refresh_token=None)
    with local_client(app) as client:
        query = start_consent(client, google)
        page = client.get("/api/config/gmail/callback", params={"state": query["state"][0], "code": "4/0-one-time-code"})
    assert page.status_code == 400 and "permission to send email was not given" in page.text
    assert app.state.gmail.client() is None


def test_connect_without_an_oauth_client_explains_what_to_set(tmp_path, google):
    app = build_app(tmp_path, google, gmail_client_id="", gmail_client_secret=None)
    with local_client(app) as client:
        page = client.get("/api/config/gmail/connect")
        status = client.get("/api/config/gmail/status").json()
    assert page.status_code == 400 and "Set GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET first" in page.text
    assert status["client_configured"] is False and "GMAIL_CLIENT_ID is not set." in status["problems"]


@pytest.mark.parametrize("path", ["/api/config/gmail/status", "/api/config/gmail/connect",
                                  "/api/config/gmail/callback?state=a&code=b"])
def test_gmail_configuration_is_only_available_on_this_computer(app, path):
    with TestClient(app, client=("203.0.113.9", 40000), follow_redirects=False) as client:
        response = client.get(path)
    assert response.status_code == 403 and response.json()["error"]["code"] == "config_local_only"


def test_a_saved_connection_wins_over_the_env_token_unless_it_belongs_to_another_client(tmp_path):
    settings = make_settings(gmail_client_id=CLIENT_ID, gmail_client_secret=CLIENT_SECRET,
                             gmail_refresh_token=ENV_TOKEN, admin_email=ADMIN_EMAIL)
    saved = {"refresh_token": "saved-token", "token_client_id": CLIENT_ID, "account": ACCOUNT}
    setup = resolve_gmail_setup(settings, saved)
    assert (setup.refresh_token, setup.token_source, setup.account) == ("saved-token", "saved", ACCOUNT)
    other = resolve_gmail_setup(settings, {**saved, "token_client_id": "another-client"})
    assert (other.refresh_token, other.token_source) == (ENV_TOKEN, "env")
    assert "Gmail was connected with a different OAuth client: connect Gmail again." in other.problems
    assert resolve_gmail_setup(settings, {"admin_email": "Head@College.edu"}).admin_email == "head@college.edu"


def test_existing_env_files_without_gmail_settings_still_work():
    setup = resolve_gmail_setup(make_settings(), {})
    assert setup.credentials is None and setup.admin_email is None
    assert setup.problems == ("GMAIL_CLIENT_ID is not set.", "GMAIL_CLIENT_SECRET is not set.",
                              "ADMIN_EMAIL is not set: the administrator will not be notified.")


# ---------- 6. secrets stay on the server ----------

def test_no_secret_reaches_a_response_or_a_log_line(tmp_path, google, caplog):
    caplog.set_level(logging.DEBUG)
    app = build_app(tmp_path, google, gmail_refresh_token=None)
    responses = []
    with local_client(app) as client:
        query = start_consent(client, google)
        responses.append(client.get("/api/config/gmail/callback",
                                    params={"state": query["state"][0], "code": "4/0-one-time-code"}))
        responses.append(create(client))
        google.refresh_error = (400, "invalid_grant")
        app.state.gmail.reload()  # a fresh client: it has to refresh, and is refused
        responses.append(create(client, description="Another issue: the eligibility page is blank."))
        responses += [client.get("/api/config/gmail/status"), client.get("/api/health")]
    assert responses[2].json()["user_email_status"] == "failed"
    secrets_ = [CLIENT_SECRET, ENV_TOKEN, "4/0-one-time-code", *google.issued_secrets]
    # The test client logs its own requests (logger "httpx2"), code included: in real use that request
    # comes from the browser, and uvicorn's access log hides the code (next test).
    app_log = "\n".join(r.getMessage() for r in caplog.records if not r.name.startswith("httpx2"))
    texts = [r.text for r in responses] + [str(dict(r.headers)) for r in responses] + [app_log]
    for secret in secrets_:
        for text in texts:
            assert secret not in text
    assert "priya.sharma@example.com" not in app_log  # addresses are not logged either
    assert repr(app.state.gmail.client()).startswith("<GmailClient account=mi***@gmail.com")
    assert CLIENT_SECRET not in repr(app.state.gmail.setup)


def test_the_access_log_hides_the_authorization_code():
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                               ("127.0.0.1:5000", "GET", "/api/config/gmail/callback?state=abc&code=4/0-one-time-code&scope=x",
                                "1.1", 200), None)
    RedactOAuthCode().filter(record)
    assert "4/0-one-time-code" not in record.getMessage()
    assert "/api/config/gmail/callback?state=abc&code=[redacted]&scope=x" in record.getMessage()


def test_the_health_check_says_only_whether_gmail_is_ready(app, client):
    assert client.get("/api/health").json()["gmail"] == {"ready": True, "admin_email_set": True}


def test_gmail_error_messages_never_repeat_google_s_text():
    from app.services.gmail import _safe_code
    assert _safe_code("invalid_grant") == "invalid_grant"
    assert _safe_code("Token has been expired or revoked.") == "unknown"
    assert GmailError("gmail_auth_failed", "x").definite is True


# ---------- the saved settings file ----------

def test_saved_settings_are_merged_and_written_whole(tmp_path):
    store = SavedConfig(tmp_path / "instance" / "campusconnect.json")
    assert store.read() == {}
    store.update_section("gmail", {"refresh_token": "t1", "account": ACCOUNT})
    store.update_section("gmail", {"account": None, "admin_email": ADMIN_EMAIL})
    assert store.section("gmail") == {"refresh_token": "t1", "admin_email": ADMIN_EMAIL}
    assert not (tmp_path / "instance" / "campusconnect.json.tmp").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows ignores POSIX file modes (folder permissions apply)")
def test_the_saved_settings_file_is_readable_by_its_owner_only(tmp_path):
    store = SavedConfig(tmp_path / "campusconnect.json")
    store.update_section("gmail", {"refresh_token": "t1"})
    assert os.stat(store.path).st_mode & 0o777 == 0o600


def test_a_broken_saved_settings_file_is_ignored(tmp_path, caplog):
    path = tmp_path / "campusconnect.json"
    path.write_text("{not json", encoding="utf-8")
    assert SavedConfig(path).read() == {}
    assert "not valid JSON" in caplog.text
