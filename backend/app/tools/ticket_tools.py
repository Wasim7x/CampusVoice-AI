"""Ticket tools: prepare -> student confirms -> create; plus cancel and status lookup.

Why creation takes two tools instead of one:
    "Ask before creating" must not depend on the model remembering a prompt rule. So:

    1. prepare_support_ticket(details): validates the details with the SAME model and checks as the
       REST API, stores them as a server-side draft for this conversation, and returns a summary.
       Nothing is written to the database.
    2. The model reads the summary out and asks "Would you like me to create this support ticket?"
    3. create_support_ticket(): takes NO arguments, so the ticket is created from exactly the details
       the student saw. The code refuses unless all of these are true:
         - a draft exists for this conversation;
         - the draft was shown in an EARLIER turn (it can't be prepared and created in one reply);
         - the student's current message is a clear yes (checked in code: services/confirmation.py).
       The ticket is then written by TicketService, and the tool returns the real ticket from the
       database. That result, not the model's wording, is the proof of success.
    4. cancel_support_ticket(): drops the draft. A "no" also drops it, and a draft that is not
       answered in the very next message expires.

The tools never touch SQL directly and never see settings or environment variables: they get a
session factory and the list of allowed email domains, nothing else.
"""

from dataclasses import replace
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import AppError
from app.schemas.ticket import TicketCreate, TicketCreatedResponse, TicketStatusResponse
from app.services.confirmation import classify_confirmation
from app.services.session_store import PendingTicket
from app.services.ticket_service import TicketService, check_email_domain
from app.tools.registry import Tool, ToolContext, ToolRegistry

RULES_FILE = Path(__file__).resolve().parent.parent / "prompts" / "ticket_rules.md"
CONFIRM_QUESTION = "Would you like me to create this support ticket?"
DEMO_TICKET_NOTICE = TicketCreatedResponse.model_fields["notice"].default


class NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TicketStatusArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket_id: str = Field(min_length=3, max_length=32, description="The ticket ID the student gave, e.g. CC-7K4M2Q.")


def _refuse(message: str) -> AppError:
    """A refusal is returned to the model as a failed tool result with this message."""
    return AppError(message, code="tool_refused", status_code=409)


def ticket_summary(data: TicketCreate) -> dict[str, str]:
    return {
        "student_name": data.student_name,
        "email": data.email,
        "category": data.category.value,
        "description": data.description,
    }


def register_ticket_tools(
    registry: ToolRegistry,
    session_factory: sessionmaker[Session],
    allowed_email_domains: list[str],
) -> None:
    def prepare(args: TicketCreate, context: ToolContext) -> dict[str, Any]:
        check_email_domain(args.email, allowed_email_domains)
        context.session.pending_ticket = PendingTicket(data=args, prepared_turn=context.turn)
        return {
            "ticket_created": False,
            "status": "awaiting_confirmation",
            "summary": ticket_summary(args),
            "next_step": (
                f"Read this summary to the student and ask: '{CONFIRM_QUESTION}' (in their language). "
                "Do not say a ticket was created. Call create_support_ticket only after they say yes "
                "in their next message."
            ),
        }

    def create(args: NoArgs, context: ToolContext) -> dict[str, Any]:
        session = context.session
        pending: PendingTicket | None = session.pending_ticket
        if pending is None:
            raise _refuse(
                "No ticket is waiting for confirmation, so NO ticket was created. Collect the details, "
                "call prepare_support_ticket, and ask the student to confirm."
            )
        if pending.prepared_turn >= context.turn:
            raise _refuse(
                "The student has not seen the summary yet, so NO ticket was created. Read the summary "
                f"to them and ask: '{CONFIRM_QUESTION}'"
            )

        answer = classify_confirmation(context.user_message)
        if answer == "no":
            session.pending_ticket = None
            raise _refuse("The student declined, so the draft was discarded and NO ticket was created.")
        if answer == "unclear":
            session.pending_ticket = replace(pending, prepared_turn=context.turn)  # keep it for one more answer
            raise _refuse(
                "The student's reply is not a clear yes, so NO ticket was created. Ask again: "
                f"'{CONFIRM_QUESTION}', or ask what they would like to change."
            )

        try:
            with session_factory() as db:
                result = TicketService(db, allowed_email_domains=allowed_email_domains).create(
                    pending.data, channel="agent"
                )
                ticket = TicketCreatedResponse.model_validate(result.ticket).model_dump(mode="json")
        except AppError as exc:
            # Keep the draft so the student can simply say yes again to retry.
            session.pending_ticket = replace(pending, prepared_turn=context.turn)
            raise AppError(
                f"The ticket was NOT created: {exc.message} The details are kept; ask if they want to try again.",
                code=exc.code,
                status_code=exc.status_code,
            ) from exc

        session.pending_ticket = None
        return {
            "ticket_created": not result.duplicate,
            "duplicate": result.duplicate,
            "ticket_id": ticket["ticket_id"],
            "status": ticket["status"],
            "category": ticket["category"],
            "created_at": ticket["created_at"],
            "email_masked": ticket["email_masked"],
            "notice": DEMO_TICKET_NOTICE,
            **({"note": "An identical ticket was created in the last few minutes; this is that ticket."}
               if result.duplicate else {}),
        }

    def cancel(args: NoArgs, context: ToolContext) -> dict[str, Any]:
        had_draft = context.session.pending_ticket is not None
        context.session.pending_ticket = None
        result: dict[str, Any] = {"cancelled": had_draft, "ticket_created": False}
        if not had_draft:
            result["note"] = "There was no ticket waiting for confirmation."
        return result

    def status(args: TicketStatusArgs, context: ToolContext) -> dict[str, Any]:
        with session_factory() as db:
            ticket = TicketService(db).get(args.ticket_id)
            data = TicketStatusResponse.model_validate(ticket).model_dump(mode="json")
        return {"ticket": data, "notice": DEMO_TICKET_NOTICE}

    registry.register(Tool(
        name="prepare_support_ticket",
        description=(
            "Step 1 of raising a support ticket. Validates the student's name, email, category and issue "
            "description and saves them as a draft for confirmation. Does NOT create the ticket."
        ),
        args_model=TicketCreate,
        handler=prepare,
        prompt_hint="validate collected ticket details and save them as a draft (does not create a ticket).",
    ))
    registry.register(Tool(
        name="create_support_ticket",
        description=(
            "Step 2: create the drafted support ticket. Takes no arguments. Call it only after the student "
            "has answered yes to the confirmation question in their latest message."
        ),
        args_model=NoArgs,
        handler=create,
        prompt_hint="create the drafted ticket, only after the student said yes to the summary.",
    ))
    registry.register(Tool(
        name="cancel_support_ticket",
        description="Discard the drafted support ticket when the student says no or wants to stop.",
        args_model=NoArgs,
        handler=cancel,
        prompt_hint="discard the draft when the student says no.",
    ))
    registry.register(Tool(
        name="get_ticket_status",
        description="Look up an existing support ticket's status by its ticket ID (for example CC-7K4M2Q).",
        args_model=TicketStatusArgs,
        handler=status,
        prompt_hint="look up the status of an existing ticket by its ID.",
    ))
    registry.add_guidance(RULES_FILE.read_text(encoding="utf-8").strip())
