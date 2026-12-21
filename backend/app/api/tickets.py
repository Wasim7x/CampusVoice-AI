from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response, status

from app.api.deps import get_notifications, get_session_store, get_ticket_service
from app.schemas.chat import SESSION_ID_PATTERN
from app.schemas.ticket import TicketCreate, TicketCreatedResponse, TicketLookupResponse
from app.services.notifications import NotificationService
from app.services.session_store import SessionStore
from app.services.ticket_service import TicketService

router = APIRouter(tags=["tickets"])

TicketServiceDep = Annotated[TicketService, Depends(get_ticket_service)]


@router.post(
    "/tickets",
    response_model=TicketCreatedResponse,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"description": "Duplicate request: the existing ticket is returned", "model": TicketCreatedResponse}},
)
def create_ticket(
    payload: TicketCreate,
    response: Response,
    service: TicketServiceDep,
    sessions: Annotated[SessionStore, Depends(get_session_store)],
    session_id: Annotated[
        str | None,
        Query(min_length=8, max_length=64, pattern=SESSION_ID_PATTERN,
              description="The conversation the ticket form was opened in (the page's ticket form sends it)."),
    ] = None,
) -> TicketCreatedResponse:
    """Create a support ticket. Works without the AI agent (direct form/API path).

    The page's ticket form sends `session_id`: the ticket is then stored with channel "form", and
    that conversation's ticket draft is finished, so Mira doesn't go on asking for details the
    student just submitted, and knows the new ticket's ID. Same TicketService, same rules and the
    same duplicate protection as a ticket created in conversation.

    Once the ticket is saved, the confirmation email (to the student) and the notification email
    (to the administrator) are sent through Gmail. `user_email_status` and `admin_email_status`
    say what happened ("sent" only when Gmail confirmed it) and `email_note` says it in words. An
    email problem never makes this request fail: the ticket exists either way.
    """
    if session_id is None:
        result = service.create(payload, channel="api")
    else:
        # The session is held while the ticket is created: a 409 (Mira is still answering a message)
        # comes before anything is written, so the form can simply be sent again.
        with sessions.turn(session_id) as session:
            result = service.create(payload, channel="form")
            session.record_form_ticket(result.ticket.ticket_id, result.ticket.category)
    if result.duplicate:
        response.status_code = status.HTTP_200_OK
    body = TicketCreatedResponse.model_validate(result.ticket)
    body.duplicate = result.duplicate
    if result.emails is not None:
        body = body.model_copy(update=result.emails.response_fields(body.email_masked))
    return body


@router.get("/tickets/{ticket_id}", response_model=TicketLookupResponse)
def get_ticket(
    service: TicketServiceDep,
    notifications: Annotated[NotificationService, Depends(get_notifications)],
    ticket_id: Annotated[str, Path(max_length=32, description="For example CC-7K4M2Q (case and dash optional)")],
) -> TicketLookupResponse:
    """Look up a ticket's status. Returns no name and a masked email, because no login is required.
    Also says what happened to its two emails (no addresses)."""
    body = TicketLookupResponse.model_validate(service.get(ticket_id))
    emails = notifications.statuses(body.ticket_id)
    if emails is not None:
        body.user_email_status, body.admin_email_status = emails.student.status, emails.admin.status
    return body
