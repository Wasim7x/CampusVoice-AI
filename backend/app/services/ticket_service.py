"""Ticket business logic: create and look up support tickets.

This service is the single source of truth for tickets. Its callers:
- the REST API (`/api/tickets`), from Stage 2; the page's ticket form uses it too (channel "form")
- the AI agent's ticket tools, from Stage 5

Neither caller writes to the database directly, and the agent can only report a ticket as created
when this service returns one.

Notification emails (pass 6, Stage 3): once a ticket is saved, `create()` hands it to the notifier
(services/notifications.py), so every caller sends the same two emails. A repeated request gets the
same ticket back and sends only what certainly was not sent. The notifier never raises: a ticket is
never lost or refused because of email.
"""

import logging
import re
import secrets
import unicodedata
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal, Protocol

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.ticket import Ticket, utcnow
from app.schemas.ticket import (
    TICKET_ID_ALPHABET,
    TICKET_ID_LENGTH,
    TICKET_ID_PATTERN,
    TicketCreate,
    TicketStatus,
)

logger = logging.getLogger("campusconnect.tickets")

DUPLICATE_WINDOW = timedelta(minutes=10)
MAX_ID_ATTEMPTS = 5

# Where a ticket came from: the REST API, the agent (conversation), or the page's ticket form.
Channel = Literal["api", "agent", "form"]


class TicketNotifier(Protocol):
    def ticket_created(self, ticket: Ticket) -> Any: ...


@dataclass
class TicketCreateResult:
    ticket: Ticket
    duplicate: bool
    emails: Any = None  # notifications.TicketEmails, or None when no notifier is set (scripts, some tests)


def generate_ticket_id() -> str:
    """Random, not sequential: sequential IDs (CC-000001, CC-000002...) would let anyone guess other
    students' ticket IDs, because lookup needs no login. 32^6 is about 1 billion possible IDs."""
    return "CC-" + "".join(secrets.choice(TICKET_ID_ALPHABET) for _ in range(TICKET_ID_LENGTH))


def normalize_ticket_id(raw: str) -> str | None:
    """Accept the ways a student might type or say an ID: 'cc-7k4m2q', 'CC 7K4M2Q', 'cc7k4m2q'.
    Returns the canonical 'CC-7K4M2Q', or None if it cannot be a valid ticket ID."""
    compact = re.sub(r"[\s\-_.]", "", raw or "").upper()
    if not compact.startswith("CC"):
        return None
    candidate = f"CC-{compact[2:]}"
    return candidate if TICKET_ID_PATTERN.match(candidate) else None


def _normalize_description(text: str) -> str:
    """Used only for duplicate detection: case, spacing and punctuation do not matter.
    Removes Unicode punctuation (category P*) rather than "non-word" characters, so Hindi vowel
    signs, which regex \\w does not count as word characters, are kept."""
    without_punctuation = "".join(ch for ch in text if not unicodedata.category(ch).startswith("P"))
    return " ".join(without_punctuation.lower().split())


def check_email_domain(email: str, allowed_domains: list[str]) -> None:
    """Raise if ALLOWED_EMAIL_DOMAINS is set and the email is not on one of them. The agent also
    calls this when it prepares a draft, so a student is never asked to confirm a ticket that
    would then be rejected."""
    if not allowed_domains:
        return
    domain = email.rsplit("@", 1)[-1]
    if not any(domain == d or domain.endswith("." + d) for d in allowed_domains):
        raise AppError(
            "Please use your college email address.",
            code="email_domain_not_allowed",
            status_code=422,
        )


class TicketService:
    def __init__(
        self,
        db: Session,
        allowed_email_domains: list[str] | None = None,
        notifier: TicketNotifier | None = None,
    ) -> None:
        self.db = db
        self.allowed_email_domains = allowed_email_domains or []
        self.notifier = notifier

    # ---------- create ----------

    def create(self, data: TicketCreate, channel: Channel = "api") -> TicketCreateResult:
        check_email_domain(data.email, self.allowed_email_domains)

        try:
            existing = self._find_recent_duplicate(data)
            if existing is not None:
                logger.info("Duplicate ticket request matched %s; no new ticket created", existing.ticket_id)
                return TicketCreateResult(ticket=existing, duplicate=True, emails=self._notify(existing))

            ticket = self._insert_with_unique_id(data, channel)
        except AppError:
            raise
        except SQLAlchemyError:
            self.db.rollback()
            logger.exception("Database error while creating a ticket")
            raise AppError(
                "We couldn't save your ticket right now. Please try again in a moment.",
                code="ticket_storage_error",
                status_code=503,
            )

        logger.info("Ticket %s created (category=%s, channel=%s)", ticket.ticket_id, ticket.category, channel)
        # Only now, with the ticket committed, are the emails sent.
        return TicketCreateResult(ticket=ticket, duplicate=False, emails=self._notify(ticket))

    def _notify(self, ticket: Ticket) -> Any:
        return self.notifier.ticket_created(ticket) if self.notifier is not None else None

    def _find_recent_duplicate(self, data: TicketCreate) -> Ticket | None:
        """Same email + same description within DUPLICATE_WINDOW returns the existing ticket.
        Protects against double clicks, retries after a slow response, and an agent repeating itself."""
        cutoff = utcnow() - DUPLICATE_WINDOW
        recent = self.db.scalars(
            select(Ticket).where(Ticket.email == data.email, Ticket.created_at >= cutoff)
        ).all()
        target = _normalize_description(data.description)
        return next((t for t in recent if _normalize_description(t.description) == target), None)

    def _insert_with_unique_id(self, data: TicketCreate, channel: Channel) -> Ticket:
        for _ in range(MAX_ID_ATTEMPTS):
            ticket = Ticket(
                ticket_id=generate_ticket_id(),
                student_name=data.student_name,
                email=data.email,
                category=data.category.value,
                description=data.description,
                status=TicketStatus.OPEN.value,
                channel=channel,
            )
            self.db.add(ticket)
            try:
                self.db.commit()
                return ticket
            except IntegrityError:
                # Only the unique ticket_id can collide; roll back and try a new random ID.
                self.db.rollback()
                logger.warning("Ticket ID collision; retrying with a new ID")
        raise AppError(
            "We couldn't create a ticket ID right now. Please try again.",
            code="ticket_id_generation_failed",
            status_code=503,
        )

    # ---------- lookup ----------

    def get(self, raw_ticket_id: str) -> Ticket:
        ticket_id = normalize_ticket_id(raw_ticket_id)
        if ticket_id is None:
            raise AppError(
                "That doesn't look like a ticket ID. Ticket IDs look like CC-7K4M2Q.",
                code="invalid_ticket_id",
                status_code=422,
            )
        try:
            ticket = self.db.scalars(select(Ticket).where(Ticket.ticket_id == ticket_id)).first()
        except SQLAlchemyError:
            logger.exception("Database error while looking up a ticket")
            raise AppError(
                "We couldn't look up tickets right now. Please try again in a moment.",
                code="ticket_storage_error",
                status_code=503,
            )
        if ticket is None:
            raise AppError(f"No ticket found with ID {ticket_id}.", code="ticket_not_found", status_code=404)
        return ticket
