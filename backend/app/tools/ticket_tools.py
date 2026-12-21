"""Ticket tools: collect details -> student confirms -> create; plus cancel and status lookup.

Why creation takes two tools instead of one:
    "Ask before creating" must not depend on the model remembering a prompt rule. So:

    1. prepare_support_ticket(any details): checks each detail it is given with the SAME rules as
       the REST API (services/ticket_fields.py) and saves the valid ones in a server-side draft for
       this conversation. Details can come one at a time, as in a spoken conversation: the draft
       keeps earlier ones, and the result says what is still missing, so the student is never asked
       twice for the same thing. Once all four are there, it returns the summary to confirm.
       Nothing is written to the database.
    2. The model reads the summary out and asks "Would you like me to create this support ticket?"
    3. create_support_ticket(): takes NO arguments, so the ticket is created from exactly the details
       the student saw. The code refuses unless all of these are true:
         - a complete summary is waiting for an answer in this conversation;
         - it was shown in an EARLIER turn (it can't be prepared and created in one reply);
         - the student's current message is a clear yes (checked in code: services/confirmation.py).
       The ticket is then written by TicketService, and the tool returns the real ticket from the
       database. That result, not the model's wording, is the proof of success.
    4. A summary that is not answered in the very next message stops waiting (a later "yes" can't
       create it), and a "no" withdraws it. The collected details stay in the draft either way, so
       the student can pause, talk about something else and carry on later: going ahead means
       showing the summary again. cancel_support_ticket() discards the draft and its details.

The tools never touch SQL directly and never see settings or environment variables: they get a
session factory and the list of allowed email domains, nothing else.
"""

import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import AppError
from app.schemas.ticket import TicketCategory, TicketCreate, TicketCreatedResponse, TicketStatusResponse
from app.services.confirmation import classify_confirmation
from app.services.session_store import PendingTicket, TicketDraft
from app.services.ticket_fields import CATEGORY_LABELS, FIELD_LABELS, check_field
from app.services.ticket_service import TicketService
from app.tools.registry import Tool, ToolContext, ToolRegistry

RULES_FILE = Path(__file__).resolve().parent.parent / "prompts" / "ticket_rules.md"
CONFIRM_QUESTION = "Would you like me to create this support ticket?"
DEMO_TICKET_NOTICE = TicketCreatedResponse.model_fields["notice"].default


class NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TicketDetailsArgs(BaseModel):
    """Any of the four details, as the student gives them; details saved earlier are kept."""

    model_config = ConfigDict(extra="forbid")

    student_name: str | None = Field(default=None, description="The student's name as they gave it.")
    email: str | None = Field(default=None, description="Email address; a spoken form like 'name at gmail dot com' is fine.")
    category: str | None = Field(
        default=None,
        description="placement_registration, eligibility, documents, technical (portal/login/website), "
                    "other, or the student's own words.",
    )
    description: str | None = Field(default=None, description="The problem in the student's words.")


class TicketStatusArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket_id: str = Field(min_length=3, max_length=32, description="The ticket ID the student gave, e.g. CC-7K4M2Q.")


def _refuse(message: str) -> AppError:
    """A refusal is returned to the model as a failed tool result with this message."""
    return AppError(message, code="tool_refused", status_code=409)


_ASKED_ABOUT_NAME = re.compile(r"\b(?:name|naam|spell|surname)\b|नाम", re.IGNORECASE)


def is_rest_of_name(saved: str | None, given: str, message: str, previous_reply: str) -> bool:
    """True when a one-word name just given is the rest of the one-word name saved earlier.

    Seen in two live runs (2026-12-20 and 21): after "Muhammad", asked for the email, the student said
    just "Wasim". Even with the per-turn note asking it to combine the parts, the model saved "Wasim"
    in place of "Muhammad" and asked for the email again. So the server keeps both parts when:
      - the saved name is one word, and the new one is a different single word;
      - the student's whole message is that word ("No, it's Wasim" stays a correction);
      - Mira's previous reply did not ask about the name (an answer to "could you repeat your name?"
        replaces it).
    The summary is read back before anything is created, so a wrong guess can still be corrected.
    """
    if not saved or len(saved.split()) != 1 or len(given.split()) != 1:
        return False
    if given.casefold() == saved.casefold():
        return False
    said = message.strip().strip(".,!?।").strip()
    return said.casefold() == given.casefold() and not _ASKED_ABOUT_NAME.search(previous_reply)


def _previous_reply(session: Any) -> str:
    for message in reversed(session.history):
        if message.role == "assistant" and message.content:
            return message.content
    return ""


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
    def prepare(args: TicketDetailsArgs, context: ToolContext) -> dict[str, Any]:
        session = context.session
        draft = session.ticket_draft or TicketDraft()
        updates: dict[str, str] = {}
        problems: list[str] = []
        notes: dict[str, str] = {}
        for name, raw in args.model_dump(exclude_none=True).items():
            if not str(raw).strip():
                continue
            check = check_field(name, str(raw), allowed_email_domains)
            if check.value is not None:
                updates[name] = check.value
                if check.confirm:
                    notes["confirm_email"] = f"It was heard with gaps between words: read {check.value} back and ask if it's right."
            elif check.options:
                choices = " or ".join(CATEGORY_LABELS[TicketCategory(o)] for o in check.options)
                notes["ask_category"] = f"Not clear which category: ask if it's about {choices}."
            else:
                problems.append(f"{FIELD_LABELS[name]}: {check.error}")

        given_name = updates.get("student_name")
        if given_name and draft.updated_turn < context.turn and is_rest_of_name(
            draft.student_name, given_name, context.user_message, _previous_reply(session),
        ):
            whole = check_field("student_name", f"{draft.student_name} {given_name}", allowed_email_domains)
            if whole.value is not None:
                updates["student_name"] = whole.value
                notes["name"] = f"Saved as the rest of the name: {whole.value}."
        draft = replace(draft, **updates, updated_turn=context.turn)
        session.ticket_draft = draft
        session.pending_ticket = None  # a summary asked about earlier no longer matches: ask again
        missing = draft.missing()
        if problems:
            saved = ", ".join(FIELD_LABELS[n] for n in draft.saved()) or "nothing yet"
            raise AppError(
                f"Not saved: {'; '.join(problems)} Ask the student for that detail again (nothing else). "
                f"Saved so far: {saved}." + "".join(f" {note}" for note in notes.values()),
                code="invalid_ticket_details", status_code=422,
            )
        if missing:
            next_step = notes.get("ask_category") or notes.get("confirm_email") or (
                f"Ask only for the {FIELD_LABELS[missing[0]]}."
            )
            if "name" in notes:
                next_step = f"{notes['name']} {next_step}"
            return {"ticket_created": False, "status": "collecting", "saved": draft.saved(),
                    "still_needed": missing, "next_step": next_step}

        data = TicketCreate(**draft.saved())  # can't fail: each detail passed the same rules
        session.pending_ticket = PendingTicket(data=data, prepared_turn=context.turn)
        return {
            "ticket_created": False,
            "status": "awaiting_confirmation",
            "summary": ticket_summary(data),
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
                "No ticket is waiting for confirmation, so NO ticket was created. Call prepare_support_ticket "
                "(with no arguments it shows the details already saved), then ask the student to confirm."
            )
        if pending.prepared_turn >= context.turn:
            raise _refuse(
                "The student has not seen the summary yet, so NO ticket was created. Read the summary "
                f"to them and ask: '{CONFIRM_QUESTION}'"
            )

        answer = classify_confirmation(context.user_message)
        if answer == "no":
            session.pending_ticket = None  # the details stay in session.ticket_draft
            raise _refuse(
                "The student declined, so NO ticket was created. The details stay saved in case they want "
                "to change something or come back to it later; call cancel_support_ticket only if they "
                "want to discard them."
            )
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
        session.ticket_draft = None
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
        session = context.session
        had_draft = session.pending_ticket is not None or session.ticket_draft is not None
        session.pending_ticket = None
        session.ticket_draft = None
        result: dict[str, Any] = {"cancelled": had_draft, "ticket_created": False}
        if not had_draft:
            result["note"] = "There was no ticket draft to cancel."
        return result

    def status(args: TicketStatusArgs, context: ToolContext) -> dict[str, Any]:
        with session_factory() as db:
            ticket = TicketService(db).get(args.ticket_id)
            data = TicketStatusResponse.model_validate(ticket).model_dump(mode="json")
        return {"ticket": data, "notice": DEMO_TICKET_NOTICE}

    registry.register(Tool(
        name="prepare_support_ticket",
        description=(
            "Step 1 of a support ticket: save the details the student gives (name, email, category, "
            "description; saved ones are kept, a new value replaces the old). Returns what is still "
            "missing, or the summary to confirm; with no arguments, what is saved. Creates nothing."
        ),
        args_model=TicketDetailsArgs,
        handler=prepare,
        prompt_hint="save ticket details as they are given; returns what is missing or the summary (creates nothing).",
    ))
    registry.register(Tool(
        name="create_support_ticket",
        description=(
            "Step 2: create the drafted ticket (no arguments), only when the student's latest message "
            "says yes to the summary."
        ),
        args_model=NoArgs,
        handler=create,
        prompt_hint="create the drafted ticket, only after the student said yes to the summary.",
    ))
    registry.register(Tool(
        name="cancel_support_ticket",
        description="Discard the ticket draft and its details, when the student wants to cancel or forget the ticket.",
        args_model=NoArgs,
        handler=cancel,
        prompt_hint="discard the draft when the student cancels the ticket (not when pausing).",
    ))
    registry.register(Tool(
        name="get_ticket_status",
        description="Look up an existing support ticket's status by its ticket ID (for example CC-7K4M2Q).",
        args_model=TicketStatusArgs,
        handler=status,
        prompt_hint="look up the status of an existing ticket by its ID.",
    ))
    registry.add_guidance(RULES_FILE.read_text(encoding="utf-8").strip())
