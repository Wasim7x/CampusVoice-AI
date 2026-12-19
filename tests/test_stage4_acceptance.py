"""Stage 4 acceptance questions, end to end through POST /api/chat with a scripted LLM.

The scripted LLM plays the model's part (choosing a tool and its filters). Everything after that
is real: the registry validates the arguments, the services search the shipped demo data, the
result goes back to the "model", and the API returns the tool events. This proves the pipeline
delivers the right records, with their DEMO labels, to the model. Whether a real model phrases the
answer honestly is checked by the live tests (tests/test_live_llm.py).
"""

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.llm.base import LLMResponse, ToolCall
from tests.conftest import make_settings
from tests.fakes import ScriptedLLM

TODAY = date(2026, 12, 18)


def call(name: str, **args) -> LLMResponse:
    return LLMResponse(content=None, finish_reason="tool_calls",
                       tool_calls=[ToolCall(id="call_1", name=name, arguments=json.dumps(args))])


def ask(message: str, *steps):
    app = create_app(make_settings())
    app.state.placements.today = lambda: TODAY
    llm = ScriptedLLM(*steps)
    app.state.llm = llm
    with TestClient(app) as client:
        response = client.post("/api/chat", json={"session_id": "stage4-test-session", "message": message})
    assert response.status_code == 200, response.text
    return response.json(), llm


def tool_data_seen_by_llm(llm) -> dict:
    tool_messages = [m for m in llm.calls[1]["messages"] if m.role == "tool"]
    body = json.loads(tool_messages[-1].content)
    assert body["ok"] is True
    return body["data"]


def record_ids(data: dict) -> set[str]:
    return {r["id"] for r in data["records"]}


def test_llm_receives_tools_and_knowledge_rules():
    _, llm = ask("hello", "Hi! How can I help?")
    first = llm.calls[0]
    assert [t["function"]["name"] for t in first["tools"]][:3] == [
        "search_placement_records", "get_company_details", "search_faqs"]
    system = first["messages"][0].content
    assert "search_placement_records" in system
    assert "Never answer these from memory" in system


def test_show_ai_internships_for_2027():
    body, llm = ask("Show AI internships for 2027.",
                    call("search_placement_records", role_keywords="AI", job_type="internship", batch="2027"),
                    "I found 3 demo AI internships for the 2027 batch...")
    data = tool_data_seen_by_llm(llm)
    assert record_ids(data) == {"demo-company-aiml-intern", "demo-vision-ai-cv-intern", "demo-language-ai-nlp-intern"}
    assert body["source"] == "agent"
    assert body["events"][0]["tool"] == "search_placement_records"
    assert body["events"][0]["ok"] is True
    assert body["events"][0]["data"]["total_matches"] == 3


def test_find_companies_requiring_python():
    body, llm = ask("Find companies requiring Python.",
                    call("search_placement_records", skills=["Python"]), "Five demo records need Python...")
    data = tool_data_seen_by_llm(llm)
    assert data["total_matches"] == 5
    # The model gets a short list (names, not every field); the full records reach the page.
    full = body["events"][0]["data"]["records"]
    assert {r["id"] for r in data["records"]} == {r["id"] for r in full}
    assert all("Python" in r["required_skills"] for r in full)


def test_cgpa_requirement_for_demo_company():
    _, llm = ask("What is the CGPA requirement for Demo Company?",
                 call("get_company_details", company="Demo Company"), "The demo record says 7.0...")
    data = tool_data_seen_by_llm(llm)
    rec = data["records"][0]
    assert rec["minimum_cgpa"] == 7.0
    assert rec["verified"] is False
    assert rec["source"] == "DEMO DATA - Not an actual college notice"
    assert rec["last_updated"] == "2026-12-18"


def test_are_there_any_verified_opportunities():
    _, llm = ask("Are there any verified opportunities available?",
                 call("search_placement_records", verified_only=True), "No verified opportunities right now.")
    data = tool_data_seen_by_llm(llm)
    assert data["total_matches"] == 0
    assert data["verified_records_in_dataset"] == 0
    assert "No records matched" in data["note"]


def test_show_opportunities_with_a_deadline():
    _, llm = ask("Show opportunities with a deadline.",
                 call("search_placement_records", has_deadline=True), "Four demo openings list a deadline...")
    data = tool_data_seen_by_llm(llm)
    assert data["total_matches"] == 4
    assert data["closed_records_hidden"] == 1
    assert all(r["deadline_status"] == "open" for r in data["records"])


def test_demo_records_are_never_presented_as_verified():
    """Every record that reaches the model, for any query, is labelled DEMO and unverified."""
    _, llm = ask("Show everything", call("search_placement_records", limit=10, include_closed=True), "...")
    data = tool_data_seen_by_llm(llm)
    assert len(data["records"]) == 8
    for r in data["records"]:
        assert r["verified"] is False
        assert r["verification_label"].startswith("DEMO DATA")
    assert "DEMO DATA" in data["dataset_notice"]


def test_hinglish_question_uses_english_filters():
    body, llm = ask("2027 batch ke liye AI wali internship batao",
                    call("search_placement_records", role_keywords="AI", job_type="internship", batch="2027"),
                    "2027 batch ke liye 3 demo AI internships mili hain...")
    assert body["language"] == "hinglish"
    assert tool_data_seen_by_llm(llm)["total_matches"] == 3
    assert "reply in Hinglish" in llm.calls[0]["messages"][0].content


def test_invalid_filter_is_sent_back_to_the_model_as_an_error():
    body, llm = ask("internships for 27 batch",
                    call("search_placement_records", batch="27"), "Which graduation year do you mean?")
    event = body["events"][0]
    assert event["ok"] is False
    assert "4-digit graduation year" in event["error"]
    assert body["reply"] == "Which graduation year do you mean?"


@pytest.mark.parametrize("question, tool_args, expected_id", [
    ("What documents are needed for placement registration?", {"query": "documents placement registration"}, "faq-documents"),
    ("Backlog hai toh kya placement me baith sakte hain?", {"query": "backlogs eligibility"}, "faq-backlogs"),
])
def test_faq_questions(question, tool_args, expected_id):
    _, llm = ask(question, call("search_faqs", **tool_args), "Generally...")
    data = tool_data_seen_by_llm(llm)
    assert data["matches"][0]["id"] == expected_id
    assert data["matches"][0]["verification_label"].startswith("General guidance")
