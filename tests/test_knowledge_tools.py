"""Knowledge tools as the LLM sees them (registry), the read-only API, and health reporting."""

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.llm.base import ToolCall
from app.tools.knowledge_tools import SearchPlacementArgs
from app.tools.registry import ToolContext
from tests.conftest import make_settings

TODAY = date(2026, 12, 18)


@pytest.fixture
def app():
    application = create_app(make_settings())
    application.state.placements.today = lambda: TODAY  # deadline status must not depend on the real date
    return application


@pytest.fixture
def api(app):
    with TestClient(app) as client:
        yield client


def execute(app, name: str, args) -> dict:
    arguments = args if isinstance(args, str) else json.dumps(args)
    result = app.state.tool_registry.execute(ToolCall(id="c1", name=name, arguments=arguments), ToolContext(session=None))
    return json.loads(result.to_message_content())


# ---------- registration and prompt ----------

def test_three_read_only_tools_are_registered(app):
    registry = app.state.tool_registry
    assert registry.names() == ["search_placement_records", "get_company_details", "search_faqs"]
    for schema in registry.schemas():
        assert "title" not in json.dumps(schema["function"]["parameters"])


def test_capability_text_lists_tools_and_knowledge_rules(app):
    text = app.state.tool_registry.capability_text()
    assert "NO tools" not in text
    assert "- search_placement_records:" in text
    assert "say so honestly" in text
    assert "Never answer these from memory" in text
    assert "Never call a demo record verified" in text
    assert "verified_records_in_dataset is 0" in text


def test_guidance_is_added_once(app):
    registry = app.state.tool_registry
    before = registry.capability_text()
    registry.add_guidance(registry._guidance[0])
    assert registry.capability_text() == before


# ---------- tool execution through the registry ----------

def test_search_tool_returns_demo_labelled_records(app):
    body = execute(app, "search_placement_records", {"role_keywords": "AI", "job_type": "internship", "batch": "2027"})
    assert body["ok"] is True
    assert body["data"]["total_matches"] == 3
    assert all("DEMO DATA" in r["verification_label"] for r in body["data"]["records"])


def test_search_tool_accepts_common_llm_formatting(app):
    # batch as a number, skills as one string, unused filters as empty strings
    body = execute(app, "search_placement_records",
                   {"batch": 2027, "skills": "Python, SQL", "company": "", "location": "", "job_type": ""})
    assert body["ok"] is True
    assert body["data"]["filters_applied"] == {"batch": "2027", "skills": ["Python", "SQL"]}


@pytest.mark.parametrize("args, message", [
    ({"batch": "27"}, "4-digit graduation year"),
    ({"student_cgpa": 12}, "less than or equal to 10"),
    ({"job_type": "contract"}, "job_type"),
    ({"limit": 50}, "limit"),
    ({"sql": "SELECT * FROM tickets"}, "Extra inputs"),
])
def test_search_tool_rejects_invalid_arguments(app, args, message):
    body = execute(app, "search_placement_records", args)
    assert body["ok"] is False
    assert message in body["error"]


def test_invalid_json_arguments_are_refused(app):
    body = execute(app, "search_placement_records", "{not json")
    assert body == {"ok": False, "error": "Tool arguments were not valid JSON."}


def test_company_and_faq_tools(app):
    company = execute(app, "get_company_details", {"company": "Demo Company"})
    assert company["data"]["records"][0]["minimum_cgpa"] == 7.0
    unknown = execute(app, "get_company_details", {"company": "Some Real Corp"})
    assert unknown["data"]["records"] == []
    faq = execute(app, "search_faqs", {"query": "documents"})
    assert faq["data"]["matches"][0]["id"] == "faq-documents"


def test_missing_data_file_becomes_a_friendly_tool_error(tmp_path):
    app = create_app(make_settings(placement_data_file=tmp_path / "missing.json"))
    body = execute(app, "search_placement_records", {})
    assert body["ok"] is False
    assert "not available right now" in body["error"]


def test_args_model_and_filters_stay_in_sync():
    from dataclasses import fields

    from app.services.placement_service import PlacementFilters
    assert set(SearchPlacementArgs.model_fields) == {f.name for f in fields(PlacementFilters)}


# ---------- read-only HTTP API (same services) ----------

def test_placements_api_search(api):
    response = api.get("/api/placements", params={"role_keywords": "AI", "job_type": "internship", "batch": "2027"})
    assert response.status_code == 200
    assert response.json()["total_matches"] == 3


def test_placements_api_skills_from_query_string(api):
    for params in [{"skills": "Python,SQL"}, [("skills", "Python"), ("skills", "SQL")]]:
        body = api.get("/api/placements", params=params).json()
        assert body["filters_applied"]["skills"] == ["Python", "SQL"]


def test_placements_api_validation(api):
    response = api.get("/api/placements", params={"batch": "27"})
    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["field"] == "batch"
    assert api.get("/api/placements", params={"unknown": "1"}).status_code == 422


def test_company_and_faq_api(api):
    assert api.get("/api/placements/company/Demo Company").json()["match_type"] == "exact"
    assert api.get("/api/placements/company/Nowhere Inc").json()["match_type"] == "none"
    assert api.get("/api/faqs", params={"query": "backlogs"}).json()["matches"][0]["id"] == "faq-backlogs"
    assert api.get("/api/faqs").status_code == 422


def test_knowledge_api_is_read_only(api):
    for method in ("post", "put", "delete"):
        assert getattr(api, method)("/api/placements").status_code == 405


def test_missing_data_file_gives_503_and_degraded_health(tmp_path):
    settings = make_settings(placement_data_file=tmp_path / "missing.json")
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/placements")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "knowledge_unavailable"
        health = client.get("/api/health").json()
    assert health["status"] == "degraded"
    assert health["knowledge"] == {"placement_records": None, "faqs": 10}
    assert any("Placement records could not be loaded" in w for w in health["warnings"])
    assert str(tmp_path) not in json.dumps(health)  # no file paths on the public endpoint


def test_health_reports_knowledge_counts(api):
    body = api.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["knowledge"] == {"placement_records": 8, "faqs": 10}
