"""In-memory conversation sessions.

Each browser tab sends a random session_id. The server keeps that conversation's recent messages,
so the LLM sees context ("What about its CGPA?" refers to the company mentioned earlier).

Why on the server rather than sent by the browser each time: from Stage 5 the session also holds
the pending ticket draft awaiting confirmation, and the browser must not be able to forge it.

Limits that keep memory bounded:
- history is trimmed to the most recent messages, cutting only at the start of a turn
  (so a tool call is never separated from its result),
- idle sessions expire after SESSION_TTL_SECONDS,
- at most MAX_SESSIONS are kept (the least recently used one is dropped first).

Trade-off (documented limitation): sessions are lost on restart and are not shared between
multiple server processes.
"""

import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from app.core.errors import AppError
from app.schemas.ticket import TicketCreate
from app.services.language import Language
from app.services.llm.base import ChatMessage
from app.services.ticket_fields import TICKET_FIELDS

SESSION_TTL_SECONDS = 2 * 60 * 60
MAX_SESSIONS = 500
MAX_HISTORY_MESSAGES = 24
# Also a size budget (about 2,000 tokens): every LLM call resends the history, and the provider's
# free plan limits tokens per minute. Older turns are dropped first; the latest turn is always kept.
MAX_HISTORY_CHARS = 8000


@dataclass(frozen=True)
class TicketDraft:
    """Ticket details collected so far, each already checked (services/ticket_fields.py).

    Kept for the whole conversation, until the ticket is created or the student cancels it, so a
    student can change the topic or pause and later carry on without repeating anything. Holding
    details is not consent: a ticket still needs the full summary shown and a clear yes in the very
    next message (PendingTicket). Frozen, so a failed turn can restore the previous draft exactly.
    """

    student_name: str | None = None
    email: str | None = None
    category: str | None = None  # a TicketCategory value
    description: str | None = None
    updated_turn: int = 0  # the last turn in which the student gave or changed a detail

    def saved(self) -> dict[str, str]:
        return {name: value for name in TICKET_FIELDS if (value := getattr(self, name))}

    def missing(self) -> list[str]:
        return [name for name in TICKET_FIELDS if not getattr(self, name)]


@dataclass(frozen=True)
class PendingTicket:
    """Validated ticket details that were shown to the student and await their yes or no.

    Frozen: a change (for example, asking again) replaces the object, so the agent can restore the
    previous draft exactly if a turn fails halfway.
    """

    data: TicketCreate
    prepared_turn: int  # the turn in which the summary was shown to the student


@dataclass
class ConversationSession:
    session_id: str
    last_active: float
    history: list[ChatMessage] = field(default_factory=list)
    turns: int = 0
    # The language of the last completed turn. Only a fallback for messages that show no language
    # ("ok", "2027"); every message with real evidence is judged on its own (services/language.py).
    language: Language | None = None
    # Server-side only: the browser cannot create or alter a draft, only answer yes or no.
    # ticket_draft: details collected so far (kept while the student pauses or changes the topic).
    # pending_ticket: the complete draft whose summary was just shown, awaiting a yes or no.
    ticket_draft: TicketDraft | None = field(default=None, repr=False)
    pending_ticket: PendingTicket | None = field(default=None, repr=False)
    # The turn in which the student asked about a ticket but the reply came without any tool (the
    # forced tool call was rejected by the provider): the next turn still requires one (agent.py).
    ticket_turn_without_tool: int | None = None
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def expire_pending(self, current_turn: int) -> None:
        """A summary can only be confirmed in the turn right after it was shown. An older one stops
        waiting for an answer, so a later, unrelated "yes" can never create a forgotten ticket.
        The collected details stay in ticket_draft: to go ahead, the summary is shown again."""
        if self.pending_ticket is not None and self.pending_ticket.prepared_turn < current_turn - 1:
            self.pending_ticket = None

    def commit_turn(
        self, messages: list[ChatMessage], max_messages: int = MAX_HISTORY_MESSAGES,
        max_chars: int = MAX_HISTORY_CHARS,
    ) -> None:
        """Add one completed turn (user message, any tool calls/results, final reply)."""
        self.history.extend(messages)
        self.turns += 1
        self.history = trim_history(self.history, max_messages, max_chars)


def _size(message: ChatMessage) -> int:
    return len(message.content or "") + sum(len(c.arguments) + len(c.name) for c in message.tool_calls)


def trim_history(history: list[ChatMessage], max_messages: int, max_chars: int | None = None) -> list[ChatMessage]:
    """Keep the most recent turns within both limits, cutting only where a turn starts (at a user
    message), so a tool result is never kept without the call it answers. The latest turn is kept
    even if it alone is over the size budget."""
    sizes = [_size(m) for m in history]
    if len(history) <= max_messages and (max_chars is None or sum(sizes) <= max_chars):
        return history
    turn_starts = [i for i, m in enumerate(history) if m.role == "user"]
    for start in turn_starts:
        if len(history) - start <= max_messages and (max_chars is None or sum(sizes[start:]) <= max_chars):
            return history[start:]
    return history[turn_starts[-1]:] if turn_starts else []


class SessionStore:
    def __init__(
        self,
        ttl_seconds: float = SESSION_TTL_SECONDS,
        max_sessions: int = MAX_SESSIONS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._max_sessions = max_sessions
        self._clock = clock
        self._sessions: OrderedDict[str, ConversationSession] = OrderedDict()
        self._lock = threading.Lock()  # protects the dict itself (FastAPI runs requests in threads)

    def __len__(self) -> int:
        return len(self._sessions)

    def get_or_create(self, session_id: str) -> ConversationSession:
        now = self._clock()
        with self._lock:
            self._drop_expired(now)
            session = self._sessions.get(session_id)
            if session is None:
                session = ConversationSession(session_id=session_id, last_active=now)
                self._sessions[session_id] = session
                while len(self._sessions) > self._max_sessions:
                    self._sessions.popitem(last=False)
            self._sessions.move_to_end(session_id)
            session.last_active = now
            return session

    def clear(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)

    def last_reply(self, session_id: str) -> str:
        """Mira's latest reply in a conversation, or "" (read-only: never creates a session).
        Speech recognition uses it as context, e.g. the company names she just listed."""
        with self._lock:
            session = self._sessions.get(session_id)
            history = list(session.history) if session is not None else []
        return next((m.content or "" for m in reversed(history) if m.role == "assistant" and m.content), "")

    @contextmanager
    def turn(self, session_id: str) -> Iterator[ConversationSession]:
        """Run one conversation turn with exclusive access to the session.

        A second message for the same session while the first is still being answered gets a 409,
        so double submissions cannot interleave and corrupt the history.
        """
        session = self.acquire(session_id)
        try:
            yield session
        finally:
            self.release(session)

    def acquire(self, session_id: str) -> ConversationSession:
        """Take exclusive access to a session (409 if a turn is already running). Pair with release().

        Split out from turn() for the streaming chat endpoint, which must refuse a busy session
        before the response starts but finishes the turn later, in a worker thread.
        """
        session = self.get_or_create(session_id)
        if not session.lock.acquire(blocking=False):
            raise AppError(
                "Please wait for my reply to your previous message.",
                code="turn_in_progress",
                status_code=409,
            )
        return session

    def release(self, session: ConversationSession) -> None:
        session.last_active = self._clock()
        session.lock.release()

    def _drop_expired(self, now: float) -> None:
        expired = [sid for sid, s in self._sessions.items() if now - s.last_active > self._ttl]
        for sid in expired:
            del self._sessions[sid]
