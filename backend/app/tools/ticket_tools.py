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

Two ways to give the details (pass 6):
    Until the student chooses, prepare_support_ticket says to offer a choice: the ticket form on
    the page, or answering here. Details given before choosing are kept (they fill in the form);
    only an explicit choice starts the questions. The form is filled in on the page and sent to
    POST /api/tickets, which uses the same TicketService and rules; the conversation path is the
    one above. A name or email heard by speech recognition is read back before going on
    (TicketDraft.to_check); the agent checks the student's "yes" / "no" in code (agent.py).

The tools never touch SQL directly and never see settings or environment variables: they get a
session factory and the list of allowed email domains, nothing else.
"""

import re
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import AppError
from app.schemas.ticket import TicketCategory, TicketCreate, TicketCreatedResponse, TicketStatusResponse
from app.services.confirmation import classify_confirmation
from app.services.session_store import PendingTicket, TicketDraft
from app.services.ticket_fields import CATEGORY_LABELS, FIELD_LABELS, check_field
from app.services.ticket_service import TicketNotifier, TicketService
from app.tools.registry import Tool, ToolContext, ToolRegistry

RULES_FILE = Path(__file__).resolve().parent.parent / "prompts" / "ticket_rules.md"
CONFIRM_QUESTION = "Would you like me to create this support ticket?"
DEMO_TICKET_NOTICE = TicketCreatedResponse.model_fields["notice"].default


class NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TicketDetailsArgs(BaseModel):
    """Any of the four details, as the student gives them; details saved earlier are kept."""

    model_config = ConfigDict(extra="forbid")

    # When to pass it is in the ticket rules (prompts/ticket_rules.md): only once the student chose.
    method: Literal["form", "conversation"] | None = None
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


CHOOSE_METHOD_STEP = {
    "voice": "Ask in one short question whether they'd like to fill out a form on the screen, or tell you "
             "the details by speaking. Don't ask for any detail yet.",
    "text": "Ask in one short question whether they'd like to fill out a form, or answer a few questions "
            "here in chat. Don't ask for any detail yet.",
}
FORM_OPEN_STEP = ("The ticket form is now open on the student's screen, with anything already given filled in: "
                  "tell them in one short sentence to check it and press Submit Ticket. Nothing is created "
                  "until they do, so don't ask for the details yourself.")
# Speech recognition mishears these most, and a wrong one means the office can't reach the student.
READ_BACK_FIELDS = ("student_name", "email")


def read_back_step(draft: TicketDraft) -> str:
    """The next step while a heard name or email waits for the student's "yes, that's right"."""
    parts = [f'the name "{draft.student_name}"' if name == "student_name" else f"the email {draft.email}"
             for name in draft.to_check]
    return (f"Speech recognition can mishear, so read back {' and '.join(parts)} exactly as saved and ask "
            f"if {'that is' if len(parts) == 1 else 'they are'} right. Ask nothing else yet.")


def _chosen_method(asked: str | None, draft: TicketDraft | None, context: ToolContext) -> str | None:
    """How the student will give the details, after this call.

    "form" from the model is taken as it is: the student asked for a form, and nothing is created
    until they review and submit it. "conversation" starts the questions, so it must be the
    student's answer to Mira's "the form, or answer here?" (offered by the previous call: the draft
    was saved last turn, still without a choice). Most answers are read in code before the model
    runs (agent.answer_ticket_question); the model's reading counts only for that answer. Seen live
    (2026-12-21): asked "Can you raise the tickets for asking Application link?", the model passed
    "conversation" on its own and asked for the name, so the choice was never offered.
    """
    if draft is None:  # a new ticket: the choice hasn't been offered yet
        return "form" if asked == "form" else None
    if asked == "form" or draft.method is not None:
        return asked or draft.method
    choice_was_offered = draft.updated_turn == context.turn - 1 and bool(draft.missing())
    return "conversation" if asked == "conversation" and choice_was_offered else None


def _still_to_check(draft: TicketDraft, updates: dict[str, str], context: ToolContext) -> tuple[str, ...]:
    """Which heard details still wait for a read-back after this call (TicketDraft.to_check).

    - A name or email that this call saved from a SPOKEN message waits for one; a typed one doesn't
      (a typed value replaces a heard one, so it no longer needs checking).
    - Re-sending a value already saved (models often repeat saved details) changes nothing.
    - If the student answered a read-back by going on to the next detail without objecting, the
      details read back are taken as right. The summary still shows everything before creating.
    """
    changed = {name for name, value in updates.items() if getattr(draft, name) != value}
    waiting = list(draft.to_check)
    if waiting and changed and draft.updated_turn < context.turn and not changed & set(waiting):
        waiting = []
    for name in READ_BACK_FIELDS:
        if context.input_mode == "voice" and name in changed and name not in waiting:
            waiting.append(name)
        elif context.input_mode != "voice" and name in updates and name in waiting:
            waiting.remove(name)
    return tuple(name for name in READ_BACK_FIELDS if name in waiting)


def ticket_summary(data: TicketCreate) -> dict[str, str]:
    return {
        "student_name": data.student_name,
        "email": data.email,
        "category": data.category.value,
        "description": data.description,
    }


# Live (2026-12-21): with only email_note in the result, the model gave the ticket ID and said
# nothing about the email. The brief asks that the student is told clearly whether it was sent.
CREATED_STEP = ("Give the ticket ID exactly, then say what email_note says, in the student's language. "
                "Say nothing else about emails, and never promise a reply.")


def without_email_statuses(data: dict[str, Any]) -> dict[str, Any]:
    """What the model is shown of a created ticket: the email_note says it in words, and the
    status codes (kept for the page's ticket card) would only add tokens."""
    return {k: v for k, v in data.items() if k not in ("user_email_status", "admin_email_status")}


def created_ticket_history(data: dict[str, Any]) -> dict[str, Any]:
    """What later turns keep: the ticket and its email note, not this turn's instruction."""
    return {k: v for k, v in without_email_statuses(data).items() if k != "next_step"}


def register_ticket_tools(
    registry: ToolRegistry,
    session_factory: sessionmaker[Session],
    allowed_email_domains: list[str],
    notifier: TicketNotifier | None = None,  # sends the emails once a ticket is saved (pass 6, Stage 3)
) -> None:
    def prepare(args: TicketDetailsArgs, context: ToolContext) -> dict[str, Any]:
        session = context.session
        draft = session.ticket_draft or TicketDraft()
        updates: dict[str, str] = {}
        problems: list[str] = []
        notes: dict[str, str] = {}
        for name, raw in args.model_dump(exclude_none=True, exclude={"method"}).items():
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
        # While the name is being read back, Mira's last reply named it: that doesn't make a second
        # part a correction, so the "did she ask about the name?" check is skipped then.
        previous = "" if "student_name" in draft.to_check else _previous_reply(session)
        if given_name and draft.updated_turn < context.turn and is_rest_of_name(
            draft.student_name, given_name, context.user_message, previous,
        ):
            whole = check_field("student_name", f"{draft.student_name} {given_name}", allowed_email_domains)
            if whole.value is not None:
                updates["student_name"] = whole.value
                notes["name"] = f"Saved as the rest of the name: {whole.value}."
        draft = replace(
            draft, **updates, updated_turn=context.turn,
            # Set only by the student's choice. Details given before choosing are kept (they fill in
            # the form); they never count as choosing to answer here.
            method=_chosen_method(args.method, session.ticket_draft, context),
            to_check=_still_to_check(draft, updates, context),
        )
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
        if draft.method is None and missing:
            # Until the student chooses, the next step is always the choice (with everything given so
            # far kept). A request that already has all four details needs no choice: the summary is next.
            return {"ticket_created": False, "status": "choose_method", "saved": draft.saved(),
                    "next_step": CHOOSE_METHOD_STEP["voice" if context.input_mode == "voice" else "text"]}
        if draft.method == "form":
            return {"ticket_created": False, "status": "form_open", "saved": draft.saved(),
                    "next_step": FORM_OPEN_STEP}
        if missing:
            next_step = (read_back_step(draft) if draft.to_check else None) or notes.get("ask_category") or (
                notes.get("confirm_email") or f"Ask only for the {FIELD_LABELS[missing[0]]}."
            )
            if "name" in notes:
                next_step = f"{notes['name']} {next_step}"
            return {"ticket_created": False, "status": "checking" if draft.to_check else "collecting",
                    "saved": draft.saved(), "still_needed": missing, "next_step": next_step}

        # Complete: the summary reads every detail back, so a separate read-back is not needed.
        session.ticket_draft = replace(draft, to_check=())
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
                result = TicketService(db, allowed_email_domains=allowed_email_domains, notifier=notifier).create(
                    pending.data, channel="agent"
                )
                ticket = TicketCreatedResponse.model_validate(result.ticket).model_dump(mode="json")
                emails = result.emails.response_fields(ticket["email_masked"]) if result.emails is not None else {}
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
            **emails,  # what happened to the two emails: Mira says only what email_note says
            **({"next_step": CREATED_STEP} if emails else {}),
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
            "Start or continue a ticket with the details or choice given (saved ones are kept). "
            "Returns the next step; creates nothing."
        ),
        args_model=TicketDetailsArgs,
        handler=prepare,
        prompt_hint="start or continue a ticket; returns the next step (creates nothing).",
    ))
    registry.register(Tool(
        name="create_support_ticket",
        description=(
            "Step 2: create the drafted ticket (no arguments), only when the student's latest message "
            "says yes to the summary."
        ),
        args_model=NoArgs,
        handler=create,
        llm_view=without_email_statuses,
        history_view=created_ticket_history,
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
