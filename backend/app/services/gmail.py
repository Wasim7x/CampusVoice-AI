"""Gmail: send notification emails through the Gmail API, with OAuth 2.0 (pass 6, Stage 3).

No Google SDK: three HTTPS endpoints, called with httpx (already used for the LLM):
  - Google's consent page, opened in the browser by GET /api/config/gmail/connect;
  - the token endpoint: the one-time code from that page -> a refresh token (once), and the refresh
    token -> a short-lived access token (about hourly);
  - Gmail's users.messages.send.

Why OAuth and not an API key: an API key identifies a Google Cloud project, not a mailbox. Sending
mail as an account needs that account's owner to agree. The scopes asked for are gmail.send (send
only: no reading of the inbox) and "openid email" (to show which account is connected).

PKCE (RFC 7636): the browser leg carries only a hash of a secret this server keeps, so a code
caught on its way back is useless without it. `state` ties the callback to a connect started here,
so a forged callback is refused.

Errors are short codes (gmail_auth_failed ...), never Google's own message text or a token.
`definite` says the email certainly was not sent; after a timeout or a server error it may have
been, so it is never sent again automatically (services/notifications.py).
"""

import base64
import binascii
import hashlib
import json
import logging
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
from email_validator import EmailNotValidError, validate_email

from app.core.config import Settings
from app.core.privacy import mask_email
from app.core.saved_config import SavedConfig

logger = logging.getLogger("campusconnect.gmail")

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
SCOPES = f"{SEND_SCOPE} openid email"

ACCESS_TOKEN_MARGIN_SECONDS = 60  # refresh a minute before Google says the access token expires
CONNECT_TIMEOUT_SECONDS = 600  # a sign-in must be finished within 10 minutes of starting it
MAX_PENDING_CONNECTS = 20
_AUTH_ERRORS = {"invalid_grant", "invalid_client", "unauthorized_client", "invalid_scope"}

TokenSource = Literal["saved", "env"]


class GmailError(Exception):
    """A Gmail or Google sign-in call failed. `code` is safe to store and show."""

    def __init__(self, code: str, detail: str, *, definite: bool = True) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail  # plain words for the person setting it up; no values from Google
        self.definite = definite  # True: the email certainly was not sent


# ---------- credentials and the client ----------

@dataclass(frozen=True)
class GmailCredentials:
    client_id: str
    client_secret: str = field(repr=False)
    refresh_token: str = field(repr=False)
    account: str | None = None  # the connected address, when known (used as the From address)


class GmailClient:
    """Sends a message as the connected account. Thread-safe; keeps one access token at a time."""

    def __init__(
        self,
        credentials: GmailCredentials,
        *,
        timeout_seconds: float = 10.0,
        transport: httpx.BaseTransport | None = None,  # tests inject a fake Google
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.credentials = credentials
        self._http = httpx.Client(timeout=timeout_seconds, transport=transport)
        self._clock = clock
        self._lock = threading.Lock()
        self._access_token: str | None = None
        self._expires_at = 0.0

    def __repr__(self) -> str:  # never show a token
        account = mask_email(self.credentials.account) if self.credentials.account else "unknown"
        return f"<GmailClient account={account}>"

    def close(self) -> None:
        self._http.close()

    def send(self, message: EmailMessage) -> str:
        """Send it and return Gmail's message ID: the only proof that it was sent."""
        raw = base64.urlsafe_b64encode(message.as_bytes(policy=policy.SMTP)).decode("ascii")
        for attempt in (1, 2):
            token = self._token(renew=attempt == 2)
            try:
                response = self._http.post(SEND_URL, json={"raw": raw}, headers={"Authorization": f"Bearer {token}"})
            except httpx.TimeoutException:
                raise GmailError("gmail_no_answer", "Gmail did not answer in time.", definite=False) from None
            except httpx.ConnectError:
                raise GmailError("gmail_unavailable", "Gmail could not be reached.") from None
            except httpx.HTTPError as exc:  # the connection broke after the request went out
                raise GmailError("gmail_unavailable", f"Network error ({type(exc).__name__}).", definite=False) from None
            if response.status_code == 200:
                message_id = _json(response).get("id")
                if not message_id:
                    raise GmailError("gmail_bad_response", "Gmail answered without a message ID.", definite=False)
                return str(message_id)
            if response.status_code == 401 and attempt == 1:
                continue  # the access token was revoked or expired early: get a new one, once
            raise _send_error(response)
        raise AssertionError("unreachable")  # pragma: no cover

    def _token(self, *, renew: bool = False) -> str:
        with self._lock:
            if not renew and self._access_token and self._clock() < self._expires_at:
                return self._access_token
            data = self._refresh()
            self._access_token = str(data["access_token"])
            lifetime = _int(data.get("expires_in"), 3600)
            self._expires_at = self._clock() + max(0, lifetime - ACCESS_TOKEN_MARGIN_SECONDS)
            return self._access_token

    def _refresh(self) -> dict[str, Any]:
        """Refresh token -> access token. Nothing has been sent yet, so every failure is definite."""
        creds = self.credentials
        try:
            response = self._http.post(TOKEN_URL, data={
                "client_id": creds.client_id,
                "client_secret": creds.client_secret,
                "refresh_token": creds.refresh_token,
                "grant_type": "refresh_token",
            })
        except httpx.HTTPError as exc:
            raise GmailError("gmail_unavailable", f"Google sign-in could not be reached ({type(exc).__name__}).") from None
        data = _json(response)
        if response.status_code == 200 and data.get("access_token"):
            return data
        if str(data.get("error")) in _AUTH_ERRORS or response.status_code in (400, 401):
            # invalid_grant: the access was revoked, or (in Testing mode) expired after 7 days.
            raise GmailError("gmail_auth_failed",
                             "Google refused the saved Gmail access: connect Gmail again "
                             f"({_safe_code(data.get('error'))}).")
        raise GmailError("gmail_unavailable", f"Google sign-in failed (HTTP {response.status_code}).")


def _send_error(response: httpx.Response) -> GmailError:
    status = response.status_code
    reason = ""
    error = _json(response).get("error")
    if isinstance(error, dict):
        reasons = [e.get("reason", "") for e in error.get("errors") or [] if isinstance(e, dict)]
        reason = str(reasons[0]) if reasons else ""
    if status == 429 or (status == 403 and "limit" in reason.lower()):
        return GmailError("gmail_rate_limited", "Gmail's sending limit was reached.")
    if status in (401, 403):
        return GmailError("gmail_auth_failed", "Gmail refused to send as this account: connect Gmail again.")
    if status == 400:
        return GmailError("gmail_rejected", "Gmail refused the message (for example, the address).")
    if status >= 500:
        return GmailError("gmail_unavailable", f"Gmail had a problem (HTTP {status}).", definite=False)
    return GmailError("gmail_error", f"Gmail returned HTTP {status}.")


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_code(value: Any) -> str:
    """Google's error codes are short identifiers; anything else is not repeated."""
    text = str(value or "unknown")
    return text if text.replace("_", "").isalnum() and len(text) <= 40 else "unknown"


# ---------- connecting an account (OAuth 2.0 authorization code + PKCE) ----------

def new_pkce_verifier() -> str:
    return secrets.token_urlsafe(64)  # 86 characters, within PKCE's 43 to 128


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def consent_url(client_id: str, redirect_uri: str, state: str, challenge: str) -> str:
    return AUTH_URL + "?" + urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": SCOPES,
        "access_type": "offline",  # ask for a refresh token, so emails can be sent later
        "prompt": "consent",  # ...every time, even if this account agreed before
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })


@dataclass(frozen=True)
class Connection:
    refresh_token: str = field(repr=False)
    account: str | None


def exchange_code(
    *,
    client_id: str,
    client_secret: str,
    code: str,
    verifier: str,
    redirect_uri: str,
    timeout_seconds: float = 10.0,
    transport: httpx.BaseTransport | None = None,
) -> Connection:
    """The one-time code from the consent page -> a refresh token and the account's address."""
    try:
        with httpx.Client(timeout=timeout_seconds, transport=transport) as http:
            response = http.post(TOKEN_URL, data={
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            })
    except httpx.HTTPError as exc:
        raise GmailError("gmail_unavailable", f"Google sign-in could not be reached ({type(exc).__name__}).") from None
    data = _json(response)
    if response.status_code != 200:
        error = _safe_code(data.get("error"))
        hint = (" Check that the redirect URI registered at Google is exactly GMAIL_REDIRECT_URI."
                if error == "redirect_uri_mismatch" else "")
        raise GmailError("gmail_auth_failed", f"Google did not accept the sign-in ({error}).{hint}")
    if SEND_SCOPE not in str(data.get("scope", "")).split():
        raise GmailError("gmail_send_not_granted",
                         "The permission to send email was not given. Connect again and tick "
                         "\"Send email on your behalf\".")
    refresh_token = data.get("refresh_token")
    if not refresh_token:
        raise GmailError("gmail_no_refresh_token", "Google sent no refresh token. Connect again.")
    return Connection(refresh_token=str(refresh_token), account=_id_token_email(data.get("id_token")))


def _id_token_email(id_token: Any) -> str | None:
    """The account's address from the ID token. Its signature is not checked: the token came
    straight from Google's token endpoint over HTTPS, which OpenID Connect accepts as proof of
    origin (Core 1.0, 3.1.3.7). It is only shown and used as the From address."""
    if not isinstance(id_token, str) or id_token.count(".") != 2:
        return None
    payload = id_token.split(".")[1]
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (ValueError, binascii.Error):
        return None
    email = claims.get("email") if isinstance(claims, dict) else None
    return email.lower() if isinstance(email, str) and "@" in email else None


# ---------- the setup in effect: saved settings first, then .env ----------

@dataclass(frozen=True)
class GmailSetup:
    client_id: str
    client_secret: str = field(repr=False)
    refresh_token: str = field(repr=False)
    token_source: TokenSource | None
    account: str | None
    admin_email: str | None
    admin_source: TokenSource | None
    problems: tuple[str, ...]  # names settings, never values

    @property
    def can_connect(self) -> bool:
        return bool(self.client_id and self.client_secret)

    @property
    def credentials(self) -> GmailCredentials | None:
        if not (self.can_connect and self.refresh_token):
            return None
        return GmailCredentials(self.client_id, self.client_secret, self.refresh_token, self.account)


def resolve_gmail_setup(settings: Settings, saved: dict[str, Any]) -> GmailSetup:
    """Each value from the app's saved settings if there, otherwise from .env (pass 6, Feature 4)."""
    client_id = str(saved.get("client_id") or settings.gmail_client_id).strip()
    client_secret = str(saved.get("client_secret") or _secret(settings.gmail_client_secret)).strip()
    problems: list[str] = []
    if not client_id:
        problems.append("GMAIL_CLIENT_ID is not set.")
    if not client_secret:
        problems.append("GMAIL_CLIENT_SECRET is not set.")

    refresh_token, token_source, account = "", None, None
    saved_token = str(saved.get("refresh_token") or "")
    if saved_token and saved.get("token_client_id") == client_id:
        refresh_token, token_source = saved_token, "saved"
        account = saved.get("account") if isinstance(saved.get("account"), str) else None
    elif _secret(settings.gmail_refresh_token):
        refresh_token, token_source = _secret(settings.gmail_refresh_token), "env"
    if saved_token and saved.get("token_client_id") != client_id:
        problems.append("Gmail was connected with a different OAuth client: connect Gmail again.")
    if client_id and client_secret and not refresh_token:
        problems.append("Gmail is not connected yet: open /api/config/gmail/connect on this computer.")

    raw_admin = str(saved.get("admin_email") or settings.admin_email).strip()
    admin_source: TokenSource | None = ("saved" if saved.get("admin_email") else "env") if raw_admin else None
    admin_email = None
    if not raw_admin:
        problems.append("ADMIN_EMAIL is not set: the administrator will not be notified.")
    else:
        try:
            admin_email = validate_email(raw_admin, check_deliverability=False).normalized.lower()
        except EmailNotValidError:
            problems.append("ADMIN_EMAIL is not a valid email address.")
            admin_source = None
    return GmailSetup(client_id, client_secret, refresh_token, token_source, account, admin_email,
                      admin_source, tuple(problems))


def _secret(value: Any) -> str:
    return value.get_secret_value().strip() if value is not None else ""


@dataclass(frozen=True)
class _PendingConnect:
    verifier: str = field(repr=False)
    client_id: str
    started: float


class GmailManager:
    """The Gmail setup in effect and its client. When the setup changes (Gmail connected, or new
    settings saved), only this is rebuilt: the rest of the app keeps running (pass 6, Feature 4)."""

    def __init__(
        self,
        settings: Settings,
        store: SavedConfig,
        *,
        transport: httpx.BaseTransport | None = None,  # tests: a fake Google; set, then reload()
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self.store = store
        self.transport = transport
        self._clock = clock
        self._lock = threading.Lock()
        self._pending: dict[str, _PendingConnect] = {}
        self._setup: GmailSetup
        self._client: GmailClient | None = None
        self.reload()

    def reload(self) -> None:
        setup = resolve_gmail_setup(self.settings, self.store.section("gmail"))
        client = None
        if setup.credentials is not None:
            client = GmailClient(setup.credentials, timeout_seconds=self.settings.gmail_timeout_seconds,
                                 transport=self.transport)
        with self._lock:
            # The previous client is not closed here: a send may still be using it. Its few
            # connections are released when it is garbage-collected.
            self._setup, self._client = setup, client

    @property
    def setup(self) -> GmailSetup:
        return self._setup

    def client(self) -> GmailClient | None:
        return self._client

    def close(self) -> None:
        if self._client is not None:
            self._client.close()

    def describe(self) -> str:
        """One line for the startup log: no values except a masked account."""
        setup = self.setup
        if setup.credentials is None:
            return "off (" + " ".join(p for p in setup.problems if "ADMIN_EMAIL" not in p) + ")"
        account = mask_email(setup.account) if setup.account else "account not known"
        admin = "administrator email set" if setup.admin_email else "no administrator email"
        return f"on ({account}, token from {setup.token_source}; {admin})"

    # ----- connecting -----

    def start_connect(self) -> str:
        """The Google consent page's address for a new sign-in."""
        setup = self.setup
        if not setup.can_connect:
            raise GmailError("gmail_client_missing",
                             "Set GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET first (see the README).")
        state, verifier = secrets.token_urlsafe(32), new_pkce_verifier()
        now = self._clock()
        with self._lock:
            self._pending = {k: v for k, v in self._pending.items() if now - v.started < CONNECT_TIMEOUT_SECONDS}
            while len(self._pending) >= MAX_PENDING_CONNECTS:
                self._pending.pop(next(iter(self._pending)))
            self._pending[state] = _PendingConnect(verifier, setup.client_id, now)
        return consent_url(setup.client_id, self.settings.gmail_redirect_uri, state, pkce_challenge(verifier))

    def finish_connect(self, state: str, code: str) -> str | None:
        """Exchange the code, save the refresh token (saved settings, not .env) and start using it.
        Returns the connected address."""
        with self._lock:
            pending = self._pending.pop(state, None)
        if pending is None or self._clock() - pending.started >= CONNECT_TIMEOUT_SECONDS:
            raise GmailError("gmail_state_invalid",
                             "This sign-in was not started here, or took longer than 10 minutes. Start again.")
        setup = self.setup
        if not setup.can_connect or setup.client_id != pending.client_id:
            raise GmailError("gmail_client_changed", "The OAuth client changed during sign-in. Start again.")
        connection = exchange_code(
            client_id=setup.client_id, client_secret=setup.client_secret, code=code,
            verifier=pending.verifier, redirect_uri=self.settings.gmail_redirect_uri,
            timeout_seconds=self.settings.gmail_timeout_seconds, transport=self.transport,
        )
        self.store.update_section("gmail", {
            "refresh_token": connection.refresh_token,
            "token_client_id": setup.client_id,  # a refresh token only works with the client that got it
            "account": connection.account,
            "connected_at": datetime.now(UTC).isoformat(timespec="seconds"),
        })
        self.reload()
        logger.info("Gmail connected (%s)", mask_email(connection.account) if connection.account else "account not known")
        return connection.account
