from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response, status

from app.api.deps import get_ticket_service
from app.schemas.ticket import TicketCreate, TicketCreatedResponse, TicketStatusResponse
from app.services.ticket_service import TicketService

router = APIRouter(tags=["tickets"])

TicketServiceDep = Annotated[TicketService, Depends(get_ticket_service)]


@router.post(
    "/tickets",
    response_model=TicketCreatedResponse,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"description": "Duplicate request: the existing ticket is returned", "model": TicketCreatedResponse}},
)
def create_ticket(payload: TicketCreate, response: Response, service: TicketServiceDep) -> TicketCreatedResponse:
    """Create a support ticket. Works without the AI agent (direct form/API path)."""
    result = service.create(payload, channel="api")
    if result.duplicate:
        response.status_code = status.HTTP_200_OK
    body = TicketCreatedResponse.model_validate(result.ticket)
    body.duplicate = result.duplicate
    return body


@router.get("/tickets/{ticket_id}", response_model=TicketStatusResponse)
def get_ticket(
    service: TicketServiceDep,
    ticket_id: Annotated[str, Path(max_length=32, description="For example CC-7K4M2Q (case and dash optional)")],
) -> TicketStatusResponse:
    """Look up a ticket's status. Returns no name and a masked email, because no login is required."""
    return TicketStatusResponse.model_validate(service.get(ticket_id))
