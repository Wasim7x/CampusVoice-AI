import pytest

from app.core.errors import AppError
from app.services.llm.base import ChatMessage, ToolCall
from app.services.session_store import SessionStore, trim_history


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_same_id_returns_same_session():
    store = SessionStore()
    assert store.get_or_create("session-aaa") is store.get_or_create("session-aaa")
    assert store.get_or_create("session-bbb") is not store.get_or_create("session-aaa")


def test_idle_sessions_expire():
    clock = FakeClock()
    store = SessionStore(ttl_seconds=60, clock=clock)
    first = store.get_or_create("session-aaa")
    clock.now += 61
    assert store.get_or_create("session-aaa") is not first  # expired -> brand-new, empty session


def test_least_recently_used_session_is_evicted():
    store = SessionStore(max_sessions=2)
    store.get_or_create("session-aaa")
    store.get_or_create("session-bbb")
    store.get_or_create("session-aaa")  # touch: now bbb is the oldest
    store.get_or_create("session-ccc")
    assert len(store) == 2
    assert "session-bbb" not in store._sessions


def test_clear_is_idempotent():
    store = SessionStore()
    store.get_or_create("session-aaa")
    store.clear("session-aaa")
    store.clear("session-aaa")
    assert len(store) == 0


def test_concurrent_turn_on_same_session_is_rejected():
    store = SessionStore()
    with store.turn("session-aaa"):
        with pytest.raises(AppError) as exc_info:
            with store.turn("session-aaa"):
                pass
    assert exc_info.value.status_code == 409
    with store.turn("session-aaa"):  # released afterwards
        pass


def _turn(n: int, with_tool: bool = False) -> list[ChatMessage]:
    messages = [ChatMessage(role="user", content=f"q{n}")]
    if with_tool:
        messages += [
            ChatMessage(role="assistant", tool_calls=[ToolCall(f"c{n}", "search", "{}")]),
            ChatMessage(role="tool", content="{}", tool_call_id=f"c{n}"),
        ]
    return messages + [ChatMessage(role="assistant", content=f"a{n}")]


def test_trim_history_cuts_only_at_turn_starts():
    history = _turn(1, with_tool=True) + _turn(2, with_tool=True) + _turn(3)
    trimmed = trim_history(history, max_messages=5)
    assert trimmed[0].role == "user"
    assert [m.content for m in trimmed if m.role == "user"] == ["q3"]
    assert trim_history(history, max_messages=100) == history
