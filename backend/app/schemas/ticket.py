"""Ticket API contracts.

Three separate models make it explicit what comes in and what goes out:
- TicketCreate          what a client may send (extra fields such as "status" are rejected)
- TicketCreatedResponse returned to the person who just created the ticket
- TicketStatusResponse  returned by the lookup endpoint. That endpoint is unauthenticated (anyone
                        with the ID can call it), so it omits the name and masks the email.
Both responses of the API also say what happened to the two notification emails (pass 6, Stage 3).
"""

import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

TICKET_ID_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I: easier to read and say aloud
TICKET_ID_LENGTH = 6
TICKET_ID_PATTERN = re.compile(rf"^CC-[{TICKET_ID_ALPHABET}]{{{TICKET_ID_LENGTH}}}$")

NAME_MIN, NAME_MAX = 2, 100
DESCRIPTION_MIN, DESCRIPTION_MAX = 10, 1000


class TicketCategory(StrEnum):
    PLACEMENT_REGISTRATION = "placement_registration"
    ELIGIBILITY = "eligibility"
    DOCUMENTS = "documents"
    TECHNICAL = "technical"
    OTHER = "other"


class TicketStatus(StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


def _collapse_spaces(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


# The field rules as plain functions, so the agent can check one detail at a time while it collects
# a ticket in conversation (services/ticket_fields.py) with exactly the rules the API applies.

def clean_name(value: str) -> str:
    value = _collapse_spaces(value)
    if not value:
        raise ValueError("Name cannot be empty.")
    if not NAME_MIN <= len(value) <= NAME_MAX:
        raise ValueError(f"Name must be between {NAME_MIN} and {NAME_MAX} characters.")
    if not any(ch.isalpha() for ch in value):  # isalpha() also accepts Hindi letters
        raise ValueError("Name must contain letters.")
    return value


def clean_description(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("Description cannot be empty.")
    if len(value) < DESCRIPTION_MIN:
        raise ValueError(f"Please describe the issue in a little more detail (at least {DESCRIPTION_MIN} characters).")
    if len(value) > DESCRIPTION_MAX:
        raise ValueError(f"Description is too long (maximum {DESCRIPTION_MAX} characters).")
    return value


class TicketCreate(BaseModel):
    """Used by both the REST API and the agent's prepare_support_ticket tool: one set of rules."""

    model_config = ConfigDict(extra="forbid")

    student_name: str = Field(description="The student's full name, exactly as they gave it.")
    email: EmailStr = Field(description="The student's email address, exactly as they gave it.")
    category: TicketCategory = Field(
        description="placement_registration, eligibility, documents, technical (portal/login/website "
                    "problems) or other."
    )
    description: str = Field(description="What the problem is, in the student's words (10-1000 characters).")

    @field_validator("student_name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return clean_name(value)

    @field_validator("email")
    @classmethod
    def lowercase_email(cls, value: str) -> str:
        return value.lower()

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str) -> str:
        return clean_description(value)


class _TicketOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ticket_id: str
    category: TicketCategory
    description: str
    status: TicketStatus
    email_masked: str
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at")
    @classmethod
    def mark_utc(cls, value: datetime) -> datetime:
        # Stored as naive UTC in SQLite; label it so JSON shows "...Z" and browsers convert correctly.
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value


# What happened to a notification email (models/notification.py explains each one).
EmailStatus = Literal["sent", "failed", "not_configured", "unconfirmed", "sending"]


class EmailDelivery(BaseModel):
    user_email_status: EmailStatus | None = Field(
        default=None, description="The confirmation email to the student. \"sent\" only when Gmail confirmed it.")
    admin_email_status: EmailStatus | None = Field(
        default=None, description="The notification email to the administrator.")


class TicketStatusResponse(_TicketOut):
    """Lookup response: no name, masked email."""


class TicketLookupResponse(TicketStatusResponse, EmailDelivery):
    """GET /api/tickets/{id}: the status, and what happened to the ticket's emails (null for a
    ticket created before notifications existed)."""


class TicketCreatedResponse(_TicketOut, EmailDelivery):
    student_name: str
    duplicate: bool = Field(
        default=False,
        description="True when an identical request was made recently and the existing ticket is returned.",
    )
    email_note: str | None = Field(
        default=None, description="One or two sentences saying which emails were sent, to show the student.")
    notice: str = "This is an application-level demo ticket, stored in CampusConnect."
