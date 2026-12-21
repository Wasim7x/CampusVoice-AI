"""Gmail connection endpoints (pass 6, Stage 3); the Configure form joins them in Stage 4.

The app has no login, so these only answer requests from the computer the app runs on
(localhost): from anywhere else, a visitor could connect their own Gmail account or read the
administrator's address (Stage 1 decision). Nothing here ever returns a key or a token.

  GET /api/config/gmail/status    what is set and where it comes from (saved settings or .env)
  GET /api/config/gmail/connect   starts the Google sign-in (opens Google's consent page)
  GET /api/config/gmail/callback  where Google sends the browser back; saves the refresh token
"""

from html import escape
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.core.errors import AppError
from app.schemas.config import GmailStatusResponse
from app.services.gmail import GmailError, GmailManager

router = APIRouter(prefix="/config", tags=["configuration"])

# The pages below carry an authorization code in their address: nothing should cache them or pass
# the address on to another site.
PAGE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def require_local_request(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host == "::1" or host == "localhost" or host.startswith("127."):
        return
    raise AppError(
        "Configuration is only available on the computer that runs CampusConnect.",
        code="config_local_only",
        status_code=403,
    )


def get_gmail(request: Request) -> GmailManager:
    return request.app.state.gmail


LocalOnly = [Depends(require_local_request)]
GmailDep = Annotated[GmailManager, Depends(get_gmail)]


@router.get("/gmail/status", response_model=GmailStatusResponse, dependencies=LocalOnly)
def gmail_status(gmail: GmailDep) -> GmailStatusResponse:
    """Whether Gmail can send, and why not. `connected` means a refresh token is set; it is
    checked with Google when the next email is sent."""
    setup = gmail.setup
    return GmailStatusResponse(
        ready=setup.credentials is not None,
        client_configured=setup.can_connect,
        connected=bool(setup.refresh_token),
        token_source=setup.token_source,
        account=setup.account,
        admin_email=setup.admin_email,
        admin_email_source=setup.admin_source,
        redirect_uri=gmail.settings.gmail_redirect_uri,
        problems=list(setup.problems),
    )


@router.get("/gmail/connect", dependencies=LocalOnly, response_model=None)
def gmail_connect(gmail: GmailDep) -> RedirectResponse | HTMLResponse:
    """Open this in the browser on the computer running the app: it goes to Google's consent page."""
    try:
        return RedirectResponse(gmail.start_connect(), status_code=302, headers=PAGE_HEADERS)
    except GmailError as exc:
        return _page("Gmail is not set up yet", exc.detail, ok=False, status_code=400)


@router.get("/gmail/callback", dependencies=LocalOnly, response_class=HTMLResponse)
def gmail_callback(
    gmail: GmailDep,
    state: Annotated[str, Query(max_length=200)] = "",
    code: Annotated[str, Query(max_length=2048)] = "",
    error: Annotated[str, Query(max_length=200)] = "",
) -> HTMLResponse:
    if error:
        reason = "you cancelled the sign-in" if error == "access_denied" else "Google reported a problem"
        return _page("Gmail was not connected", f"Nothing was saved: {reason}.", ok=False, status_code=400)
    if not state or not code:
        return _page("Gmail was not connected", "This page must be opened by Google after you sign in.",
                     ok=False, status_code=400)
    try:
        account = gmail.finish_connect(state, code)
    except GmailError as exc:
        return _page("Gmail was not connected", exc.detail, ok=False, status_code=400)
    sent_as = f" as {account}" if account else ""
    admin = ("" if gmail.setup.admin_email
             else " No administrator email is set yet (ADMIN_EMAIL), so only students will be emailed.")
    return _page("Gmail connected", f"Notification emails will be sent{sent_as}.{admin} You can close this tab.",
                 ok=True)


def _page(title: str, message: str, *, ok: bool, status_code: int = 200) -> HTMLResponse:
    colour = "#047857" if ok else "#b91c1c"
    body = (
        "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        f"<title>{escape(title)} · CampusConnect</title>"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"></head>"
        "<body style=\"font-family:Arial,Helvetica,sans-serif;max-width:560px;margin:48px auto;padding:0 16px;color:#1f2937\">"
        f"<h1 style=\"font-size:22px;color:{colour}\">{escape(title)}</h1>"
        f"<p style=\"font-size:16px;line-height:1.5\">{escape(message)}</p>"
        "<p><a href=\"/\">Back to CampusConnect</a></p></body></html>"
    )
    return HTMLResponse(body, status_code=status_code, headers=PAGE_HEADERS)
