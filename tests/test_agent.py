"""Agent loop tests with a scripted fake LLM (deterministic: no network, no key)."""

import json
from datetime import date

import pytest
from pydantic import BaseModel, ConfigDict

from app.core.errors import AppError
from app.services.agent import FALLBACK_REPLY, Agent
from app.services.llm.base import LLMResponse, LLMUnavailableError, ToolCall
from app.services.prompt_builder import load_system_template
from app.services.session_store import ConversationSession
from app.tools.registry import Tool, ToolRegistry
from tests.fakes import ScriptedLLM

TODAY = date(2026, 12, 18)


class EchoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str


def make_agent(llm, registry=None, **kwargs):
    return Agent(llm=llm, registry=registry or ToolRegistry(), system_template=load_system_template(), today=lambda: TODAY, **kwargs)


def new_session():
    return ConversationSession(session_id="session-test", last_active=0.0)


def echo_registry(handler=None):
    calls = []

    def default_handler(args, context):
        calls.append(args.text)
        return {"echo": args.text}

    registry = ToolRegistry()
    registry.register(Tool(name="echo_tool", description="Echo text back.", args_model=EchoArgs,
                           handler=handler or default_handler, prompt_hint="echo text for testing"))
    return registry, calls


def tool_call(name="echo_tool", arguments='{"text": "hi"}', call_id="call_1"):
    return LLMResponse(content=None, tool_calls=[ToolCall(id=call_id, name=name, arguments=arguments)], finish_reason="tool_calls")


def tool_result_sent_to_llm(llm, call_index=1):
    tool_messages = [m for m in llm.calls[call_index]["messages"] if m.role == "tool"]
    return json.loads(tool_messages[-1].content)


# ---------- basic turns ----------

def test_simple_reply_is_returned_and_stored():
    llm = ScriptedLLM("Hello! How can I help?")
    session = new_session()
    result = make_agent(llm).run_turn(session, "Hi there")

    assert result.reply == "Hello! How can I help?"
    assert result.language == "en"
    assert result.events == []
    assert llm.roles(0) == ["system", "user"]
    assert llm.calls[0]["tools"] is None  # no tools registered in Stage 3
    assert [(m.role, m.content) for m in session.history] == [("user", "Hi there"), ("assistant", "Hello! How can I help?")]


def test_system_prompt_contains_safety_rules_date_and_capabilities():
    llm = ScriptedLLM("ok")
    make_agent(llm).run_turn(new_session(), "Hello")
    system = llm.calls[0]["messages"][0].content
    assert "Today's date is 18 December 2026" in system
    assert "Never invent" in system
    assert "DEMO DATA" in system
    assert "You currently have NO tools connected" in system
    assert "reply in English" in system
    assert "$" not in system  # every template placeholder was filled


@pytest.mark.parametrize(
    ("message", "language", "hint"),
    [
        ("Mujhe placement ke liye kaunse documents chahiye?", "hinglish", "reply in Hinglish using Roman letters"),
        ("मुझे प्लेसमेंट के लिए कौन से दस्तावेज़ चाहिए?", "hi", "reply in Hindi using Devanagari"),
    ],
)
def test_language_hint_follows_the_student(message, language, hint):
    llm = ScriptedLLM("ok")
    result = make_agent(llm).run_turn(new_session(), message)
    assert result.language == language
    assert hint in llm.calls[0]["messages"][0].content


def test_conversation_context_is_sent_on_the_next_turn():
    llm = ScriptedLLM("Which company do you mean?", "Thanks, noted.")
    agent, session = make_agent(llm), new_session()
    agent.run_turn(session, "What is the CGPA cut-off?")
    agent.run_turn(session, "Demo Company")

    second_call = [(m.role, m.content) for m in llm.calls[1]["messages"][1:]]
    assert second_call == [
        ("user", "What is the CGPA cut-off?"),
        ("assistant", "Which company do you mean?"),
        ("user", "Demo Company"),
    ]
    assert session.turns == 2


def test_empty_llm_reply_uses_fallback():
    result = make_agent(ScriptedLLM("   ")).run_turn(new_session(), "Hello")
    assert result.reply == FALLBACK_REPLY


def test_llm_failure_leaves_history_untouched():
    session = new_session()
    agent = make_agent(ScriptedLLM("First answer", LLMUnavailableError("down")))
    agent.run_turn(session, "First question")
    with pytest.raises(LLMUnavailableError):
        agent.run_turn(session, "Second question")
    assert [m.content for m in session.history] == ["First question", "First answer"]


def test_tool_call_without_registered_tools_is_ignored():
    llm = ScriptedLLM(LLMResponse(content="I can't look that up yet.", tool_calls=[ToolCall("c1", "made_up_tool", "{}")]))
    result = make_agent(llm).run_turn(new_session(), "Search placements")
    assert result.reply == "I can't look that up yet."
    assert result.events == []


# ---------- tool loop (registry is empty in Stage 3, but the mechanism is tested now) ----------

def test_tool_call_is_validated_executed_and_result_returned_to_llm():
    registry, calls = echo_registry()
    llm = ScriptedLLM(tool_call(), "The tool said hi.")
    session = new_session()
    result = make_agent(llm, registry).run_turn(session, "Use the tool")

    assert calls == ["hi"]
    assert result.reply == "The tool said hi."
    assert [(e.tool, e.ok, e.data) for e in result.events] == [("echo_tool", True, {"echo": "hi"})]
    assert llm.roles(1) == ["system", "user", "assistant", "tool"]
    assert tool_result_sent_to_llm(llm) == {"ok": True, "data": {"echo": "hi"}}
    schema = llm.calls[0]["tools"][0]["function"]
    assert schema["name"] == "echo_tool"
    assert "title" not in json.dumps(schema["parameters"])
    assert "echo_tool: echo text for testing" in llm.calls[0]["messages"][0].content
    assert [m.role for m in session.history] == ["user", "assistant", "tool", "assistant"]


@pytest.mark.parametrize(
    ("arguments", "expected_error"),
    [
        ('{"text": 5}', "Invalid arguments"),
        ('{"wrong": "x"}', "Invalid arguments"),
        ("{not json", "not valid JSON"),
        ('["a list"]', "must be a JSON object"),
    ],
)
def test_invalid_tool_arguments_never_reach_the_handler(arguments, expected_error):
    registry, calls = echo_registry()
    llm = ScriptedLLM(tool_call(arguments=arguments), "Sorry, that didn't work.")
    result = make_agent(llm, registry).run_turn(new_session(), "Use the tool")
    assert calls == []
    assert result.events[0].ok is False
    sent = tool_result_sent_to_llm(llm)
    assert sent["ok"] is False and expected_error in sent["error"]


def test_unknown_tool_is_refused():
    registry, calls = echo_registry()
    llm = ScriptedLLM(tool_call(name="delete_database"), "I can't do that.")
    result = make_agent(llm, registry).run_turn(new_session(), "Delete everything")
    assert calls == []
    assert "Unknown tool 'delete_database'" in tool_result_sent_to_llm(llm)["error"]
    assert result.events[0].ok is False


def test_tool_exceptions_become_honest_errors():
    def crashing(args, context):
        raise RuntimeError("internal secret detail")

    registry, _ = echo_registry(handler=crashing)
    llm = ScriptedLLM(tool_call(), "Sorry, that failed.")
    make_agent(llm, registry).run_turn(new_session(), "Use the tool")
    error = tool_result_sent_to_llm(llm)["error"]
    assert "was not completed" in error
    assert "internal secret detail" not in error


def test_expected_service_errors_pass_their_message_to_the_llm():
    def not_found(args, context):
        raise AppError("No ticket found with ID CC-ZZZZZZ.", code="ticket_not_found", status_code=404)

    registry, _ = echo_registry(handler=not_found)
    llm = ScriptedLLM(tool_call(), "I couldn't find that ticket.")
    make_agent(llm, registry).run_turn(new_session(), "Check CC-ZZZZZZ")
    assert tool_result_sent_to_llm(llm)["error"] == "No ticket found with ID CC-ZZZZZZ."


def test_tool_loop_is_bounded():
    registry, calls = echo_registry()
    llm = ScriptedLLM(*[tool_call(call_id=f"c{i}") for i in range(4)], tool_call(call_id="c_last"))
    result = make_agent(llm, registry, max_tool_rounds=4).run_turn(new_session(), "Loop forever")
    assert len(llm.calls) == 5
    assert [c["tool_choice"] for c in llm.calls] == ["auto"] * 4 + ["none"]
    assert len(calls) == 4  # the 5th (forbidden) tool call is not executed
    assert result.reply == FALLBACK_REPLY
