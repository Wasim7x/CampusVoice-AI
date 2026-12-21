"""Conversation quality pass: short intro, natural style, list-then-details, request size, language.

A scripted LLM plays the model; the registry, tools, demo data, sessions and prompts are real.
Whether a real model follows the style and listing rules is checked by the live tests
(tests/test_live_llm.py, "quality" scenarios); here we check what the model is given.
"""

import json
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.main import create_app
from app.services.agent import Agent
from app.services.llm.base import ChatMessage, LLMResponse, ToolCall
from app.services.prompt_builder import load_system_template
from app.services.session_store import ConversationSession, trim_history
from app.tools.registry import Tool, ToolRegistry
from tests.conftest import make_settings
from tests.fakes import ScriptedLLM

ROOT = Path(__file__).resolve().parent.parent
SESSION = "quality-test-session"


def call(name, **args):
    return LLMResponse(content=None, finish_reason="tool_calls",
                       tool_calls=[ToolCall(id=f"call_{name}", name=name, arguments=json.dumps(args))])


@pytest.fixture
def app():
    application = create_app(make_settings())
    application.state.placements.today = lambda: date(2026, 12, 19)
    return application


def say(client, message, input_mode="text"):
    response = client.post("/api/chat", json={"session_id": SESSION, "message": message, "input_mode": input_mode})
    assert response.status_code == 200, response.text
    return response.json()


def tool_results(llm, call_index):
    return [json.loads(m.content) for m in llm.calls[call_index]["messages"] if m.role == "tool"]


# ---------- 1. a short introduction, said once ----------

def test_the_spoken_welcome_is_short():
    app_js = (ROOT / "frontend" / "js" / "app.js").read_text(encoding="utf-8")
    assert 'const WELCOME_TEXT = "Hi, I\'m Mira, your CampusConnect AI assistant. How can I help you today?";' in app_js


def test_mira_is_told_not_to_introduce_herself_again():
    system = load_system_template().template
    assert "The app has already introduced you: don't introduce yourself again or list what you can do unless asked" in system


# ---------- 3. natural, human style ----------

def test_style_rules_ask_for_short_natural_answers():
    system = load_system_template().template
    for rule in (
        "friendly, professional person at the campus helpdesk",
        "1 to 3 sentences",
        "natural transitions",
        "details only when asked",
        'not every reply starts with "Sure" or "Absolutely"',
        'Never say "As an AI assistant"',
        "understand follow-ups",
        "don't repeat what the student already knows",
        "No headings",
        'End with a specific follow-up only when it helps ("Want to hear its eligibility?"), not "Anything else?"',
        "never about records, tools or the database",
    ):
        assert rule in system, rule


# ---------- 4. a short list first, details on request ----------

def test_a_search_gives_the_model_a_short_list_and_the_page_the_full_records(app):
    llm = ScriptedLLM(call("search_placement_records", job_type="internship", batch="2027"), "Here are some...")
    app.state.llm = llm
    with TestClient(app) as client:
        body = say(client, "What internship opportunities are available for the 2027 batch?")

    seen = tool_results(llm, 1)[0]["data"]
    assert seen["total_matches"] == 5
    for record in seen["records"]:
        assert {"company", "role", "verified", "verification_label"} <= record.keys()
        # Details are not in the list, so the model can't pour them into a "which ones?" answer.
        assert not {"required_skills", "stipend_or_ctc", "location", "application_url", "source"} & record.keys()
    assert "DEMO DATA" in seen["dataset_notice"]  # the honesty notice always reaches the model
    assert "get_company_details" in seen["details"]

    full = body["events"][0]["data"]["records"]  # the page's Sources list still gets everything
    assert all({"source", "last_updated", "required_skills"} <= r.keys() for r in full)


def test_rules_ask_for_role_and_company_only_then_details_on_request(app):
    rules = app.state.tool_registry.capability_text()
    assert 'first say how many ("There are five internships for the 2027 batch")' in rules
    assert '"Role – Company" (at most 5; if more matched, say so)' in rules
    assert "No other details. Then ask which one they'd like to hear about." in rules
    assert "work out which one from the conversation, call get_company_details" in rules
    assert "Responsibilities and duration never are; if asked, say so." in rules
    # A live run said "The record doesn't list a minimum CGPA, stipend or application deadline"
    # unasked: gaps are mentioned only when the student asks about them.
    assert '"not specified" or "not provided" means it isn\'t listed: skip it unless asked' in rules


def test_a_follow_up_fetches_the_full_record_and_history_keeps_only_names(app):
    llm = ScriptedLLM(
        call("search_placement_records", job_type="internship", batch="2027"),
        "1. AI/ML Intern – Demo Company ... Would you like details on any of these?",
        call("get_company_details", company="Demo Vision AI"),
        "The Computer Vision Intern role at Demo Vision AI...",
    )
    app.state.llm = llm
    with TestClient(app) as client:
        say(client, "What internship opportunities are available for the 2027 batch?")
        say(client, "Tell me more about the Computer Vision internship.")

    # Turn 2, first call: the earlier search is only a list of names now.
    earlier = tool_results(llm, 2)[0]["data"]
    assert "earlier_result_summary" in earlier
    assert {"company": "Demo Vision AI", "role": "Computer Vision Intern"} in earlier["records"]
    assert all(set(r) == {"company", "role"} for r in earlier["records"])
    # Turn 2, second call: the record asked about arrives in full.
    details = tool_results(llm, 3)[-1]["data"]["records"][0]
    assert details["company"] == "Demo Vision AI"
    assert {"minimum_cgpa", "required_skills", "location", "stipend_or_ctc", "deadline", "application_url"} <= details.keys()


def test_ticket_results_stay_whole_in_history_so_ids_remain_checkable(app):
    from tests.test_mira import ASK, DETAILS, report

    llm = ScriptedLLM(
        call("prepare_support_ticket", **DETAILS), ASK,
        call("create_support_ticket"), report,
        lambda messages: f"Yes, your ticket is {json.loads([m for m in messages if m.role == 'tool'][-1].content)['data']['ticket_id']}.",
    )
    app.state.llm = llm
    with TestClient(app) as client:
        say(client, "Please raise a ticket for my placement registration error")
        created = say(client, "yes")
        ticket_id = created["events"][0]["data"]["ticket_id"]
        later = say(client, "What was my ticket number again?")
    # The ID from two turns ago is still in the history the model gets, so repeating it is allowed
    # (a ticket ID that no tool returned would be replaced by the safety check).
    assert ticket_id in later["reply"]
    assert later["reply"] != "" and "couldn't verify" not in later["reply"]


# ---------- 2. request size: the cause of the "try again in 30-50 seconds" errors ----------

def _request_chars(messages, tools) -> int:
    return len(json.dumps([m.to_openai() for m in messages], ensure_ascii=False)) + len(json.dumps(tools))


def test_requests_stay_small_through_a_realistic_conversation(app):
    """Groq's free plan allows 8,000 tokens a minute (measured 2026-12-19). Before this pass a
    placement follow-up sent ~22,900 characters (~5,700 tokens) per call and grew with every turn,
    so 2-3 exchanges hit the limit. This guards the reduced size (about 4 characters per token)."""
    llm = ScriptedLLM(
        "Hi! I'm doing well. What can I help you with?",
        call("search_placement_records", job_type="internship", batch="2027"), "Here are five...",
        call("get_company_details", company="Demo Vision AI"), "Demo Vision AI's Computer Vision Intern...",
        call("search_placement_records", job_type="internship", batch="2027"), "2027 batch ke liye...",
        call("get_company_details", company="Demo Company"), "The AI/ML Intern at Demo Company...",
        "You're welcome!",
    )
    app.state.llm = llm
    with TestClient(app) as client:
        for message in [
            "Hello Mira, how are you?",
            "What internship opportunities are available for the 2027 batch?",
            "Tell me more about the Computer Vision internship.",
            "Mujhe 2027 batch ke liye internships batao.",
            "Tell me more about the first opportunity.",
            "ok thanks",
        ]:
            say(client, message)

    sizes = [_request_chars(c["messages"], c["tools"]) for c in llm.calls]
    # Was < 16,000 (largest 15,770). The conversational ticket rules and the short-reply / one-question
    # rules added ~540 characters (~130 tokens) to every call: largest ~16,430. The demo-data rule
    # ("don't say so unless asked") added ~60 more: largest 16,483 (2026-12-20). The natural-conversation
    # rules (count first, specific follow-ups, no "record/tool" talk, no promised email) added ~230
    # after trimming the ticket tool descriptions: largest 16,713 (2026-12-21). Groq counted 2,565
    # prompt tokens for a first call of ~12,600 characters (~4.9 characters per token), so that is
    # ~45 tokens per call. The ticket form choice (prepare_support_ticket's `method` argument, with its
    # description shortened to pay for it) added 29: largest 16,742 (2026-12-21, pass 6 Stage 2).
    # The ticket rules now say to call prepare_support_ticket first, even with no details, and how to
    # pass a form request (the live form bug, 2026-12-21); the tool description was shortened again:
    # largest 16,794. The next rule needs room made for it first.
    assert max(sizes) < 16800, sizes
    # Later turns are not much bigger than early ones: old records are not resent.
    assert sizes[-1] - sizes[0] < 4500, sizes


def test_tool_schemas_are_compact(app):
    schemas = app.state.tool_registry.schemas()
    text = json.dumps(schemas)
    assert '{"type": "null"}' not in text and '"default": null' not in text
    assert "Used by both the REST API" not in text  # a developer docstring is not for the model
    assert len(text) < 4600


def test_history_has_a_size_budget_and_cuts_only_at_turn_starts():
    def turn(n, size):
        return [ChatMessage(role="user", content=f"q{n}"), ChatMessage(role="assistant", content="x" * size)]

    history = turn(1, 3000) + turn(2, 3000) + turn(3, 3000)
    trimmed = trim_history(history, max_messages=24, max_chars=7000)
    assert [m.content for m in trimmed if m.role == "user"] == ["q2", "q3"]
    # The latest turn is kept even if it alone is over the budget.
    assert [m.content for m in trim_history(turn(1, 9000), 24, 7000) if m.role == "user"] == ["q1"]


def test_a_failing_result_view_falls_back_to_the_full_result():
    class Args(BaseModel):
        pass

    def broken_view(data):
        raise KeyError("missing")

    registry = ToolRegistry()
    registry.register(Tool(name="demo_tool", description="d", args_model=Args,
                           handler=lambda args, ctx: {"answer": 42}, llm_view=broken_view))
    result = registry.execute(ToolCall(id="c1", name="demo_tool", arguments="{}"), context=None)
    assert result.ok and json.loads(result.to_message_content())["data"] == {"answer": 42}


# ---------- 5. language: the switch is said firmly ----------

def _agent(llm):
    return Agent(llm=llm, registry=ToolRegistry(), system_template=load_system_template(), today=lambda: date(2026, 12, 19))


def test_a_switch_is_announced_firmly_in_the_prompt():
    llm = ScriptedLLM("I'm well, thanks!", "Haan, yeh rahi internships...", "Sure, here are the details.")
    agent, session = _agent(llm), ConversationSession(session_id="s", last_active=0.0)
    agent.run_turn(session, "Hello Mira, how are you?")
    agent.run_turn(session, "Mujhe 2027 batch ke liye internships batao.")
    agent.run_turn(session, "Tell me more about the first opportunity.")

    second = llm.calls[1]["messages"][0].content
    third = llm.calls[2]["messages"][0].content
    assert "has just switched from English to Hinglish" in second
    assert "reply in Hinglish using Roman letters" in second
    assert "has just switched from Hinglish to English" in third
    assert "switched" not in llm.calls[0]["messages"][0].content  # nothing to switch from yet


def test_staying_in_the_same_language_is_not_called_a_switch():
    llm = ScriptedLLM("Sure.", "Of course.")
    agent, session = _agent(llm), ConversationSession(session_id="s", last_active=0.0)
    agent.run_turn(session, "What internships are there?")
    agent.run_turn(session, "Tell me about the first one.")
    assert "switched" not in llm.calls[1]["messages"][0].content


# ---------- the page: waits are shown, and the page waits long enough ----------

def test_the_page_shows_server_waits_and_allows_for_them():
    api_js = (ROOT / "frontend" / "js" / "api.js").read_text(encoding="utf-8")
    app_js = (ROOT / "frontend" / "js" / "app.js").read_text(encoding="utf-8")
    assert 'event.type === "wait"' in api_js and "onWait?.(event.seconds)" in api_js
    assert "const CHAT_TIMEOUT_MS = 120000;" in api_js  # > one 35 s wait per call, twice
    assert "onWait: (seconds) => conversation.setDetail(waitText(seconds))" in app_js  # voice mode too
