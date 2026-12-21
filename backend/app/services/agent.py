"""The CampusConnect agent: one conversation turn = one call to `Agent.run_turn()`.

The loop:
    system prompt + recent history + new user message
        -> LLM
        -> did the LLM ask for tools?
             yes: run each through the ToolRegistry (validated), append the real results, ask the LLM again
             no:  that text is the reply
    (at most MAX_TOOL_ROUNDS rounds; the last round forbids tools so the loop always ends)

Design choices:
- Voice and text both arrive here as text, so there is exactly one agent logic path.
- The reply language is decided per message (services/language.py), with the session's previous
  language as the fallback for messages too short to show one. The decision and its reason go into
  the system prompt, so the model switches when the student switches.
- The turn is committed to history only after it succeeds. If the LLM fails mid-turn, history is
  unchanged, so a retry starts cleanly.
- Every LLM call resends the history, and Groq's free plan allows 8,000 tokens a minute. So the
  model sees a short list from a placement search, and later turns keep placement and FAQ results
  only as the names they contained (tool "history views"). A follow-up such as "tell me more about
  the first one" then fetches that one record fresh, which is also what keeps details accurate.
- `events` records every tool call and its real result. The UI renders cards from these events
  (for example "Ticket CC-7K4M2Q created"), not from the LLM's wording, so what the student sees
  as data is always real data.
- Ticket safety (Stage 5): a pending ticket draft is restored if the turn fails, and a reply that
  mentions a ticket ID which no tool returned and the student never typed is replaced, because
  an LLM's success message is not proof that anything happened.
- Tickets in conversation: details collected so far live on the server (session.ticket_draft), and
  each turn's prompt says which are saved and whether the student is still on the ticket or has
  moved on (ticket_note). So nothing is asked twice, even after the history is trimmed, and a
  paused ticket is not brought up again unless the student returns to it.
- The reverse also holds (Stage 9): if a ticket was really created and the LLM then fails before
  writing its reply, the turn is not reported as an error. The student gets a reply built from
  the database result, so a real action is never hidden behind "the assistant is unavailable".
"""

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date
from string import Template
from typing import Any

from app.services.confirmation import classify_readback
from app.services.language import Language, LanguageDecision, LanguageReason, analyze_language
from app.services.llm.base import ChatMessage, LLMBadResponseError, LLMProvider, wait_listener
from app.services.prompt_builder import build_system_prompt
from app.services.session_store import ConversationSession
from app.services.ticket_fields import FIELD_LABELS, match_method, mentions_form
from app.tools.registry import ToolContext, ToolRegistry
from app.tools.ticket_tools import CONFIRM_QUESTION, ticket_summary

logger = logging.getLogger("campusconnect.agent")

MAX_TOOL_ROUNDS = 4
FALLBACK_REPLY = "Sorry, I couldn't put together an answer just now. Could you rephrase your question?"

# Anything that looks like a ticket ID, including invalid ones such as CC-000000.
_TICKET_ID_LIKE = re.compile(r"\b[Cc]{2}[-\s]?[A-Z0-9]{6}\b")
# Hyphen look-alikes inside an ID (gpt-oss writes "CC\u20117K4M2Q" with a non-breaking hyphen). They are
# turned into a plain "-" so the ID check, the spoken copy and copy-paste all see a normal ID.
_ID_WITH_ODD_HYPHEN = re.compile(r"\b([Cc]{2})[\u2010-\u2015\u2212\uFE58\uFE63\uFF0D]([A-Z0-9]{6})\b")
# gpt-oss sometimes writes several replies in one answer, and Groq joins them with no space:
# "Got it. What's your email address?Please share your email address." In a live run the glued
# reply stayed in the history and the next answer was seven questions in a row. A sentence end
# followed directly by a capital letter (or by Devanagari after ? ! ।) marks a join; normal text has
# a space there. "B.Tech", "Ph.D." and "Priya.Sharma@gmail.com" are not joins.
_GLUED_REPLY = re.compile(
    r"(?:[?!।]|(?<=[A-Za-z]{2})\.|(?<=[0-9)\"'’])\.)"
    r"(?=(?:[A-Z][a-z’'\s]|[\u0900-\u097F])[^\s@/]*(?:\s|$))"
)
# A demo-data tag after a name or a list heading: "(DEMO DATA)", "*(demo record, not an official
# notice)*". The prompt asks for no such notes in normal answers (the page's Sources list shows each
# record's status, and the student can always ask); this removes the tag form that still slips
# through, from the screen, the spoken copy and the history. Only a bracketed note made of demo or
# sample wording goes: "(Demo Company)" is a name and stays, and a sentence answering "is this
# official?" is never touched.
_TAG = (r"[*_]*\(\s*(?:demo|sample)(?:\s+(?:data|records?|listings?|entr(?:y|ies)))?"
        r"(?:\s*[,;:–—-]\s*not\s[^()\n]*)?\s*\)[*_]*")
_DATA_TAG = re.compile(rf"^[ \t]*{_TAG}[ \t]*|[ \t]*{_TAG}", re.IGNORECASE | re.MULTILINE)
# The model narrating the conversation instead of talking: "(Waiting for user response)", "*waits
# for your answer*", "Awaiting your confirmation." Students heard these read aloud during ticket
# collection. A reply never needs them, so they are removed (screen, spoken copy and history).
_STAGE_DIRECTION = re.compile(
    r"[ \t]*[*_(\[]+\s*(?:waiting|awaiting|waits)\b[^)\]\n]*?"
    r"\b(?:response|reply|answer|input|confirmation|user|student|you)\b[^)\]\n]*?[)\]*_]+"
    r"|(?:^|(?<=[.!?।]\s))(?:I'?m\s+|I\s+am\s+|Now\s+)?(?:waiting|awaiting)\s+(?:for\s+)?(?:the\s+|your\s+)?"
    r"(?:user'?s?\s+|student'?s?\s+)?(?:response|reply|answer|input|confirmation)\b[.!]?",
    re.IGNORECASE | re.MULTILINE,
)
# "The record doesn't list an application link": the tools say "records" everywhere, and the model
# kept saying it in every live run, even with a prompt rule against it. A person at a helpdesk would
# say "the listing". Only "the/this/that/its record(s)" changes, so "a demo record", "placement
# records" and the idiom "for the record" stay as written.
_RECORD_TALK = re.compile(r"(?<!for )\b(the|this|that|its)\s+record(s?)\b", re.IGNORECASE)
_IN_THE_RECORD = re.compile(r"\b(listed|mentioned|included|specified|given|provided)\s+in\s+(?:the|this|that|its)\s+records?\b",
                            re.IGNORECASE)  # "isn't listed in the record" -> "isn't listed"
# A filler word after the reply's closing question ("What's your email address? Okay."): the model
# answering for the student. It is dropped.
_TRAILING_FILLER = re.compile(r"(?<=\?)\s+(?:okay|ok|alright|all right|sure|got it|great|thanks|thank you)[.!]*\s*$",
                              re.IGNORECASE)
# A piece of a glued reply that asks the student for something, with or without a question mark
# ("Please describe the issue."). Nothing after it is kept (see _first_reply).
_ASKS = re.compile(r"\?|^(?:please\s+|kindly\s+)?(?:could you|can you|would you|tell me|share|describe|provide|"
                   r"give me|send|spell|let me know)\b", re.IGNORECASE)
# Words that ask for a support ticket (or a complaint) in English, Hinglish or Hindi.
_TICKET_WORDS = re.compile(r"\b(?:tickets?|complaints?|complain)\b|टिकट|शिकायत", re.IGNORECASE)


def _about_a_ticket(text: str) -> bool:
    """The message is about a ticket: it names one, or mentions a form. "Can you give me a form for
    filling Names...?" was answered with questions live, because nothing made that turn go through
    the server. Requiring a tool still lets the model pick any tool: asked "Is there an application
    form for the Infosys internship?", it searched placements (live, 2026-12-21)."""
    return bool(_TICKET_WORDS.search(text)) or mentions_form(text)


# Used when a ticket was created but the LLM failed before replying. Filled from the tool result.
TICKET_CREATED_REPLY = {
    "en": "Your support ticket is {ticket_id} (status: {status}). I couldn't finish the rest of my reply "
          "just now, so please ask again if you need anything else.",
    "hi": "आपका सपोर्ट टिकट {ticket_id} है (स्थिति: {status})। मैं अभी अपना पूरा जवाब नहीं दे सकी, "
          "कुछ और चाहिए तो कृपया दोबारा पूछें।",
    "hinglish": "Aapka support ticket {ticket_id} hai (status: {status}). Main abhi apna poora jawab nahi "
                "de payi, kuch aur chahiye toh please dobara poochiye.",
}
UNVERIFIED_TICKET_REPLY = {
    "en": "Sorry, I couldn't verify the ticket details for that answer, so I won't give you a ticket ID "
          "I can't confirm. Please ask me again, or ask me to check a ticket's status with its ID.",
    "hi": "माफ़ कीजिए, मैं उस जवाब के टिकट विवरण की पुष्टि नहीं कर सकी, इसलिए मैं बिना पुष्टि वाला टिकट आईडी "
          "नहीं दूँगी। कृपया दोबारा पूछें, या अपने टिकट आईडी से उसका स्टेटस जाँचने को कहें।",
    "hinglish": "Sorry, main us jawab ke ticket details verify nahi kar payi, isliye main bina confirm kiya "
                "ticket ID nahi dungi. Please dobara poochiye, ya apne ticket ID se status check karne ko kahiye.",
}


@dataclass
class ToolEventRecord:
    tool: str
    ok: bool
    data: dict[str, Any] | None = None
    error: str | None = None


@dataclass
class _TurnState:
    """What a turn has done so far; kept outside _run_turn so a failure can still be reported."""

    decision: LanguageDecision
    new_messages: list[ChatMessage]
    events: list[ToolEventRecord] = field(default_factory=list)
    # What the code read from the student's answer to Mira's last ticket question (a read-back or
    # the form-or-speaking choice), told to the model in this turn's ticket note.
    ticket_answer: str | None = None
    # Smaller versions of this turn's tool results for the saved history, by message position.
    history_content: dict[int, str] = field(default_factory=dict)

    @property
    def language(self) -> Language:
        return self.decision.language

    def messages_for_history(self) -> list[ChatMessage]:
        """This turn's messages as later turns will see them: placement and FAQ results shrink to
        the names they contained (ticket results stay whole, so their IDs stay checkable). Later
        questions then fetch details again instead of every request resending old records."""
        return [
            replace(message, content=self.history_content[index]) if index in self.history_content else message
            for index, message in enumerate(self.new_messages)
        ]


@dataclass
class AgentResult:
    reply: str
    language: Language
    events: list[ToolEventRecord] = field(default_factory=list)
    # Set when this turn prepared a ticket draft: the details the student is being asked to confirm.
    pending_ticket: dict[str, str] | None = None
    # Why that language: "request" ("Hindi mein samjhao"), "script", "words", "context" (too short
    # to tell, so the conversation's language) or "default".
    language_reason: LanguageReason = "words"
    # What the reply asks the student for, from the server's ticket state (not the model's words):
    # a ticket detail ("student_name", "email", "category", "description") or "confirmation". The
    # page listens longer for a name, an email or a description (they are said slowly, in parts).
    # "method" when it asks whether to use the ticket form or answer here.
    expects: str | None = None
    # Set when the reply offers the two ways to give ticket details (the page shows both as buttons),
    # or when the student chose the form (the page opens it). The details saved so far fill it in.
    ticket_choice: dict[str, str] | None = None
    ticket_form: dict[str, str] | None = None


class Agent:
    def __init__(
        self,
        llm: LLMProvider,
        registry: ToolRegistry,
        system_template: Template,
        today: Callable[[], date] = date.today,
        max_tool_rounds: int = MAX_TOOL_ROUNDS,
    ) -> None:
        self.llm = llm
        self.registry = registry
        self.system_template = system_template
        self.today = today
        self.max_tool_rounds = max_tool_rounds

    def run_turn(
        self,
        session: ConversationSession,
        user_text: str,
        input_mode: str = "text",
        on_tool: Callable[[str], None] | None = None,
        on_wait: Callable[[float], None] | None = None,
        speech_uncertain: bool = False,
    ) -> AgentResult:
        """One conversation turn. `on_tool(name)` is called just before each tool runs, so the page
        can show what is really happening ("Searching placement records…"); `on_wait(seconds)` when
        the AI service asks us to wait before retrying (its per-minute limit). `speech_uncertain`:
        the page's speech recognizer was unsure, or the start or end of what was said may be missing."""
        turn = session.turns + 1
        session.expire_pending(turn)
        pending_before = session.pending_ticket
        draft_before = session.ticket_draft
        state = _TurnState(
            decision=analyze_language(user_text, previous=session.language),
            new_messages=[ChatMessage(role="user", content=user_text)],
            ticket_answer=answer_ticket_question(session, turn, user_text),
        )
        listening = wait_listener.set(on_wait)
        try:
            return self._run_turn(session, user_text, turn, input_mode, on_tool, state, speech_uncertain)
        except Exception as exc:
            created = next(
                (e for e in state.events
                 if e.tool == "create_support_ticket" and e.ok and e.data and e.data.get("ticket_id")),
                None,
            )
            if created is not None:
                # The ticket exists in the database, so the student must be told, even though the
                # model failed before writing its reply.
                logger.warning("LLM failed after a ticket was created; replying from the tool result (%s)",
                               type(exc).__name__)
                return self._report_created_ticket(session, state, created)
            # The turn failed (e.g. the LLM became unavailable), so the student never saw its reply.
            # Restore the draft as it was, so a confirmation question they never saw can't be answered.
            session.pending_ticket = pending_before
            session.ticket_draft = draft_before
            raise
        finally:
            wait_listener.reset(listening)

    def _report_created_ticket(
        self, session: ConversationSession, state: _TurnState, created: ToolEventRecord
    ) -> AgentResult:
        data = created.data or {}
        reply = TICKET_CREATED_REPLY[state.language].format(
            ticket_id=data["ticket_id"], status=data.get("status", "open")
        )
        # The history keeps the tool result, so the ID stays verifiable in later turns.
        state.new_messages.append(ChatMessage(role="assistant", content=reply))
        session.commit_turn(state.messages_for_history())
        session.language = state.language
        return AgentResult(reply=reply, language=state.language, events=state.events, pending_ticket=None,
                           language_reason=state.decision.reason)

    def _run_turn(
        self,
        session: ConversationSession,
        user_text: str,
        turn: int,
        input_mode: str,
        on_tool: Callable[[str], None] | None,
        state: _TurnState,
        speech_uncertain: bool = False,
    ) -> AgentResult:
        language = state.language
        system = ChatMessage(
            role="system",
            content=build_system_prompt(
                self.system_template,
                today=self.today(),
                language=language,
                capabilities=self.registry.capability_text(),
                input_mode=input_mode,
                language_reason=state.decision.reason,
                previous_language=session.language,
                speech_uncertain=speech_uncertain,
                ticket_note=ticket_note(session, turn, state.ticket_answer),
            ),
        )
        new_messages = state.new_messages
        tools = self.registry.schemas() or None
        context = ToolContext(session=session, user_message=user_text, turn=turn, input_mode=input_mode)
        events = state.events
        reply = ""
        must_use_tool = _ticket_turn(session, turn, user_text)
        forced_call_failed = False

        for round_number in range(self.max_tool_rounds + 1):
            last_round = round_number == self.max_tool_rounds
            if last_round:
                tool_choice = "none"
            elif round_number == 0 and must_use_tool:
                tool_choice = "required"
            else:
                tool_choice = "auto"
            messages = [system, *session.history, *new_messages]
            try:
                response = self.llm.complete(messages, tools=tools, tool_choice=tool_choice)
            except LLMBadResponseError:
                if tool_choice != "required":
                    raise
                # Live runs (2026-12-21): Groq rejected 5 of 22 forced calls with 400
                # tool_use_failed, mostly when the model would rather just ask a question ("Can you
                # raise a ticket?"). Forcing a tool must never cost the student their answer.
                logger.warning("The forced tool call failed; asking again without forcing it")
                forced_call_failed = True
                response = self.llm.complete(messages, tools=tools, tool_choice="auto")

            if response.tool_calls and tools and not last_round:
                new_messages.append(
                    ChatMessage(role="assistant", content=response.content, tool_calls=response.tool_calls)
                )
                for call in response.tool_calls:
                    if on_tool is not None:
                        on_tool(call.name)
                    result = self.registry.execute(call, context)
                    events.append(ToolEventRecord(tool=call.name, ok=result.ok, data=result.data, error=result.error))
                    new_messages.append(
                        ChatMessage(role="tool", content=result.to_message_content(), tool_call_id=call.id)
                    )
                    later = result.to_history_content()
                    if later != new_messages[-1].content:
                        state.history_content[len(new_messages) - 1] = later
                continue

            reply = _without_stage_directions(
                _without_data_tags(_first_reply(_plain_id_hyphens((response.content or "").strip())))
            )
            break

        if not reply:
            logger.warning("LLM returned no usable text; sending fallback reply")
            reply = FALLBACK_REPLY
        form_ids = [t.ticket_id for t in session.form_tickets]
        if _has_unverified_ticket_id(reply, [*session.history, *new_messages], form_ids):
            logger.warning("Reply mentioned a ticket ID that no tool returned; replaced it")
            reply = UNVERIFIED_TICKET_REPLY[language]

        new_messages.append(ChatMessage(role="assistant", content=reply))
        if forced_call_failed and not events and _about_a_ticket(user_text):
            session.ticket_turn_without_tool = turn  # so the next answer (a name, say) is still saved
        session.commit_turn(state.messages_for_history())
        session.language = language  # the fallback for the next message if it shows no language
        logger.info(
            "Turn %d done (language=%s via %s, input=%s, tools=%s)",
            session.turns, language, state.decision.reason, input_mode, [e.tool for e in events] or "none",
        )
        pending = session.pending_ticket
        pending_summary = None
        if pending is not None and pending.prepared_turn == turn:
            pending_summary = {**ticket_summary(pending.data), "question": CONFIRM_QUESTION}
        offered = _ticket_step(events)
        prefill = session.ticket_draft.saved() if session.ticket_draft is not None else {}
        return AgentResult(reply=reply, language=language, events=events, pending_ticket=pending_summary,
                           language_reason=state.decision.reason, expects=_expected_answer(session, turn, events),
                           ticket_choice=prefill if offered == "choose_method" else None,
                           ticket_form=prefill if offered == "form_open" else None)


def _ticket_turn(session: ConversationSession, turn: int, user_text: str) -> bool:
    """True when this turn's first model call must call a tool: the student asks for a ticket, or
    is answering ticket questions (a detail was saved, or the summary was shown, last turn).

    Live runs showed why: asked "Can you raise a ticket?", the model asked for the name without
    calling prepare_support_ticket, and kept collecting details in its own words for four turns.
    Nothing was saved on the server, so the per-turn ticket note (what is saved and still needed)
    never appeared: a name said in two parts became "Wasim", and the email was asked for twice.
    Requiring a tool lets the model still choose which one (save a detail, look up a ticket,
    cancel, or search placements if the student changed the subject); it just can't skip saving.
    """
    if _about_a_ticket(user_text) or session.ticket_turn_without_tool == turn - 1:
        return True
    pending, draft = session.pending_ticket, session.ticket_draft
    if pending is not None and pending.prepared_turn == turn - 1:
        return True
    return draft is not None and draft.updated_turn == turn - 1


def _expected_answer(session: ConversationSession, turn: int, events: list[ToolEventRecord]) -> str | None:
    """What this turn's reply asks for, read from the server's ticket state after a ticket tool ran.
    While a heard name or email is read back, it is that detail: the answer may be a corrected one."""
    if not any(e.tool in ("prepare_support_ticket", "create_support_ticket") for e in events):
        return None
    pending, draft = session.pending_ticket, session.ticket_draft
    if pending is not None and pending.prepared_turn == turn:
        return "confirmation"
    if draft is None or draft.method == "form":
        return None
    if draft.method is None and draft.missing():
        return "method"
    if draft.to_check:
        return draft.to_check[0]
    if draft.missing():
        return draft.missing()[0]
    return None


def _ticket_step(events: list[ToolEventRecord]) -> str | None:
    """The status of this turn's last successful prepare_support_ticket call ("choose_method", ...)."""
    for event in reversed(events):
        if event.tool == "prepare_support_ticket" and event.ok and event.data:
            return event.data.get("status")
    return None


def answer_ticket_question(session: ConversationSession, turn: int, user_text: str) -> str | None:
    """Read the student's answer to Mira's last ticket question in code, before the model runs.

    Two questions have answers that code can check reliably, so they don't depend on the model:
      - a read-back ("I heard Muhammad Wasim, is that right?"): a clear yes marks the details as
        checked; a clear no clears them, so they are asked again (a correction in the same message,
        "no, it's Wasim Khan", is then saved by the model and read back in turn);
      - the choice between the ticket form and answering here.
    Anything else ("unclear") is left to the model. Returns a note for this turn's prompt, or None.
    Called after the turn's snapshot, so a failed turn restores the draft as it was.
    """
    draft = session.ticket_draft
    if draft is None or draft.updated_turn != turn - 1:
        return None
    if draft.method is None and draft.missing():  # Mira asked: the form, or answering here?
        method = match_method(user_text)
        if method is None:
            return None
        session.ticket_draft = replace(draft, method=method)
        return ("The student chose the ticket form." if method == "form"
                else "The student chose to give the details here, one at a time.")
    if draft.method == "conversation" and draft.to_check:
        labels = " and ".join(FIELD_LABELS[name] for name in draft.to_check)
        answer = classify_readback(user_text)
        if answer == "yes":
            session.ticket_draft = replace(draft, to_check=())
            return f"The student confirmed the {labels} you read back."
        if answer == "no":
            session.ticket_draft = replace(draft, to_check=(), **{name: None for name in draft.to_check})
            return (f"The student said the {labels} you read back is wrong, so it was cleared: save the right "
                    "one if they gave it, otherwise ask for it again.")
    return None


def ticket_note(session: ConversationSession, turn: int, answer: str | None = None) -> str | None:
    """Where an unfinished ticket stands, for this turn's system prompt (None without one).

    The details live on the server, not only in the chat history (which is trimmed), so the model
    never asks again for something the student already gave. The wording separates "the student is
    answering ticket questions" from "the student moved on": in the second case the ticket waits,
    and the model is told not to bring it up again unless the student does. `answer` is what the
    code read from the student's reply to the last ticket question (answer_ticket_question).
    Tickets created with the form are listed too: they were made outside the chat.
    """
    form = _form_ticket_note(session)
    draft_note = _draft_note(session, turn, answer)
    return " ".join(part for part in (form, draft_note) if part) or None


def _form_ticket_note(session: ConversationSession) -> str | None:
    if not session.form_tickets:
        return None
    made = ", ".join(f"{t.ticket_id} ({t.category})" for t in session.form_tickets)
    return f"Created by the student with the ticket form (real tickets, already confirmed to them): {made}."


def _draft_note(session: ConversationSession, turn: int, answer: str | None) -> str | None:
    pending, draft = session.pending_ticket, session.ticket_draft
    if draft is None:
        return None
    if draft.method == "form":
        if answer:  # chosen in this very message: prepare_support_ticket opens the form
            return f"{answer} Call prepare_support_ticket to open it."
        return ("The ticket form is open on the student's screen. If they ask about it, tell them to fill it "
                "in and press Submit Ticket; don't collect the details yourself.")
    saved = draft.saved()
    have = ", ".join(
        f"{FIELD_LABELS[name]} {json.dumps(value, ensure_ascii=False)}" if name != "description" else "description"
        for name, value in saved.items()
    ) or "nothing yet"
    missing = ", ".join(FIELD_LABELS[name] for name in draft.missing())
    details = f"Saved: {have}." + (f" Still needed: {missing}." if missing else "")
    if pending is not None and pending.prepared_turn == turn - 1:
        return (f"Ticket: you just showed the summary and asked to confirm. {details} Only a clear yes creates "
                "it; a correction updates it; another topic leaves it for later.")
    if draft.updated_turn == turn - 1:
        if draft.method is None and draft.missing():
            return (f"Ticket: you asked whether they'd like the form or to answer here. {details} Save their "
                    "choice (or any detail they give) with prepare_support_ticket; don't ask for a detail yet.")
        name = saved.get("student_name", "")
        name_part = (f" The name is one word so far: if the student now gives another part of it, save the "
                     f"whole name (\"{name}\" plus that part).") if name and " " not in name else ""
        answered = f" {answer}" if answer else ""
        return (f"Ticket in progress.{answered} {details}{name_part} If the student is answering, save it with "
                "prepare_support_ticket, then follow its next step. If they ask something "
                "else, pause or stop, follow them: the details stay saved for later.")
    return (f"A ticket is on hold. {details} Don't mention it unless the student brings it up; then carry on "
            "from these details without asking for them again.")


def _canonical_id(raw: str) -> str:
    return "CC-" + re.sub(r"[^A-Z0-9]", "", raw.upper())[2:]


def _plain_id_hyphens(text: str) -> str:
    return _ID_WITH_ODD_HYPHEN.sub(r"\1-\2", text)


def _without_data_tags(text: str) -> str:
    return _DATA_TAG.sub("", text).strip()


def _without_stage_directions(text: str) -> str:
    cleaned = _TRAILING_FILLER.sub("", _STAGE_DIRECTION.sub("", text))
    cleaned = _IN_THE_RECORD.sub(r"\1", cleaned)
    cleaned = _RECORD_TALK.sub(lambda m: f"{m.group(1)} listing{m.group(2)}", cleaned)
    return re.sub(r"[ \t]{2,}", " ", cleaned).strip()


def _first_reply(text: str) -> str:
    """Undo glued replies (see _GLUED_REPLY): keep the text up to its first question.

    A reply asks at most one question, so anything after it is the model running ahead
    (asking the next detail before the student answered, or answering for the student: "Please
    describe the issue.Okay."). A request without a question mark counts as the question. Pieces
    before it stay, with the missing space put back, except one that repeats a piece already kept
    (seen live: "Your ticket has been created with ID CC-….Your ticket has been created with ID CC-….").
    """
    pieces, start = [], 0
    for join in _GLUED_REPLY.finditer(text):
        pieces.append(text[start:join.end()].strip())
        start = join.end()
    if not pieces:
        return text
    pieces.append(text[start:].strip())
    kept: list[str] = []
    seen: set[str] = set()
    for piece in pieces:
        same = " ".join(piece.casefold().split()).rstrip(".!। ")
        if same in seen:
            continue
        seen.add(same)
        kept.append(piece)
        if _ASKS.search(piece):
            break
    logger.warning("The model wrote %d replies glued together; kept %d", len(pieces), len(kept))
    return " ".join(kept)


def _has_unverified_ticket_id(reply: str, messages: list[ChatMessage], form_ids: list[str] | None = None) -> bool:
    """True if the reply names a ticket ID that is not in any tool result or student message.

    IDs can legitimately come from create_support_ticket / get_ticket_status results, from the
    student typing their own ID, or from a ticket the student created with the form (`form_ids`,
    returned by the database). Anything else was produced by the model, so it must not be shown.
    """
    mentioned = {_canonical_id(m) for m in _TICKET_ID_LIKE.findall(reply)}
    if not mentioned:
        return False
    known = {
        _canonical_id(m)
        for msg in messages
        if msg.role in ("user", "tool") and msg.content
        for m in _TICKET_ID_LIKE.findall(_plain_id_hyphens(msg.content))
    } | {_canonical_id(i) for i in form_ids or []}
    return not mentioned <= known
