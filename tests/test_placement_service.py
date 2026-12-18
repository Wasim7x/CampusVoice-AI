"""Placement data loading, validation, reload and structured search."""

import json
import os
from datetime import date
from pathlib import Path

import pytest

from app.core.config import DATA_DIR
from app.schemas.knowledge import PlacementDataset
from app.services.data_source import JsonDataSource, KnowledgeUnavailableError
from app.services.placement_service import DEMO_LABEL, NOT_SPECIFIED, PlacementFilters, PlacementService
from app.services.text_match import compact, token_set

TODAY = date(2026, 12, 18)
SHIPPED_FILE = DATA_DIR / "placement_records.json"
DEMO_SOURCE = "DEMO DATA - Not an actual college notice"


def record(**overrides) -> dict:
    base = {
        "id": "rec-one",
        "company": "Alpha Labs",
        "role": "AI/ML Intern",
        "job_type": "internship",
        "eligible_batches": ["2027"],
        "minimum_cgpa": 7.0,
        "required_skills": ["Python"],
        "tags": ["ai"],
        "location": "Bengaluru",
        "stipend_or_ctc": None,
        "deadline": None,
        "application_url": None,
        "source": DEMO_SOURCE,
        "last_updated": "2026-12-18",
        "verified": False,
        "notes": None,
    }
    base.update(overrides)
    return base


def write_dataset(path: Path, records: list[dict]) -> Path:
    path.write_text(json.dumps({"dataset_notice": "Test dataset notice.", "records": records}), encoding="utf-8")
    return path


def service_for(path: Path) -> PlacementService:
    return PlacementService(JsonDataSource(path, PlacementDataset, "placement records"), today=lambda: TODAY)


@pytest.fixture
def shipped() -> PlacementService:
    return service_for(SHIPPED_FILE)


def ids(result: dict) -> list[str]:
    return [r["id"] for r in result["records"]]


# ---------- the shipped demo dataset ----------

def test_shipped_dataset_loads_and_is_all_demo(shipped):
    dataset = shipped.source.get()
    assert len(dataset.records) == 8
    assert "DEMO DATA" in dataset.dataset_notice
    for r in dataset.records:
        assert r.verified is False, r.id
        assert "DEMO" in r.source.upper(), r.id
        assert r.application_url is None, r.id  # no made-up links


def test_every_returned_record_carries_source_date_and_demo_label(shipped):
    result = shipped.search(PlacementFilters(limit=10))
    assert result["records"]
    for r in result["records"]:
        assert r["verified"] is False
        assert r["verification_label"] == DEMO_LABEL
        assert r["source"] == DEMO_SOURCE
        assert r["last_updated"] == "2026-12-18"


# ---------- acceptance-style queries on the shipped data ----------

def test_ai_internships_for_2027(shipped):
    result = shipped.search(PlacementFilters(role_keywords="AI", job_type="internship", batch="2027"))
    assert set(ids(result)) == {"demo-company-aiml-intern", "demo-vision-ai-cv-intern", "demo-language-ai-nlp-intern"}
    assert result["filters_applied"] == {"role_keywords": "AI", "job_type": "internship", "batch": "2027"}


def test_companies_requiring_python(shipped):
    result = shipped.search(PlacementFilters(skills=["python"], limit=10))  # case-insensitive
    assert result["total_matches"] == 5
    for r in result["records"]:
        assert "Python" in r["required_skills"]


def test_cgpa_requirement_for_demo_company(shipped):
    result = shipped.company_details("Demo Company")
    assert result["match_type"] == "exact"
    assert ids(result) == ["demo-company-aiml-intern"]
    assert result["records"][0]["minimum_cgpa"] == 7.0


def test_no_verified_opportunities_in_demo_data(shipped):
    result = shipped.search(PlacementFilters(verified_only=True))
    assert result["total_matches"] == 0
    assert result["records"] == []
    assert result["verified_records_in_dataset"] == 0
    assert "No records matched" in result["note"]


def test_opportunities_with_a_deadline_hide_closed_ones(shipped):
    result = shipped.search(PlacementFilters(has_deadline=True, limit=10))
    assert result["total_matches"] == 4
    assert all(r["deadline_status"] == "open" for r in result["records"])
    assert result["closed_records_hidden"] == 1  # the 2026-12-01 frontend role has passed
    deadlines = [r["deadline"] for r in result["records"]]
    assert deadlines == sorted(deadlines)  # soonest first


def test_closed_records_included_on_request(shipped):
    result = shipped.search(PlacementFilters(has_deadline=True, include_closed=True, limit=10))
    closed = [r for r in result["records"] if r["deadline_status"] == "closed"]
    assert [r["id"] for r in closed] == ["demo-web-studio-frontend-fresher"]
    assert result["closed_records_hidden"] == 0


# ---------- individual filters (small controlled dataset) ----------

@pytest.fixture
def small(tmp_path) -> PlacementService:
    return service_for(write_dataset(tmp_path / "p.json", [
        record(id="ai-intern"),
        record(id="chennai-web", company="Beta Web", role="Frontend Developer", job_type="full_time",
               eligible_batches=["2026"], minimum_cgpa=6.0, required_skills=["JavaScript", "Node.js"],
               tags=["web"], location="Chennai"),
        record(id="no-cgpa", company="Gamma Fin", role="Backend Intern", minimum_cgpa=None,
               required_skills=["Python", "SQL"], tags=["backend"], location=None, deadline="2027-01-05"),
        record(id="high-cgpa", company="Delta Vision", role="Computer Vision Intern", minimum_cgpa=8.5,
               eligible_batches=["2027", "2028"], tags=["ai", "computer vision"], location="Remote",
               deadline="2027-02-01"),
    ]))


def test_role_keyword_matches_whole_words_only(small):
    # "ai" must not match "Chennai" (substring), only real AI roles/tags.
    assert set(ids(small.search(PlacementFilters(role_keywords="AI")))) == {"ai-intern", "high-cgpa"}


def test_role_keywords_ignore_generic_words_and_plurals(small):
    result = small.search(PlacementFilters(role_keywords="computer vision internships"))
    assert ids(result)[0] == "high-cgpa"


def test_generic_only_keywords_do_not_filter(small):
    assert small.search(PlacementFilters(role_keywords="internship opportunities"))["total_matches"] == 4


def test_batch_filter(small):
    assert set(ids(small.search(PlacementFilters(batch="2028")))) == {"high-cgpa"}
    assert set(ids(small.search(PlacementFilters(batch="2026")))) == {"chennai-web"}


def test_student_cgpa_filter_keeps_unspecified_minimums(small):
    result = small.search(PlacementFilters(student_cgpa=6.5))
    assert set(ids(result)) == {"chennai-web", "no-cgpa"}
    no_cgpa = next(r for r in result["records"] if r["id"] == "no-cgpa")
    assert no_cgpa["minimum_cgpa"] == NOT_SPECIFIED


def test_skill_matching_ignores_case_and_punctuation(small):
    assert ids(small.search(PlacementFilters(skills=["nodejs"]))) == ["chennai-web"]
    assert set(ids(small.search(PlacementFilters(skills=["SQL", "javascript"])))) == {"no-cgpa", "chennai-web"}


def test_company_location_and_job_type_filters(small):
    assert ids(small.search(PlacementFilters(company="gamma"))) == ["no-cgpa"]
    assert ids(small.search(PlacementFilters(location="remote"))) == ["high-cgpa"]
    assert ids(small.search(PlacementFilters(job_type="full_time"))) == ["chennai-web"]


def test_missing_fields_are_reported_not_invented(small):
    rec = small.search(PlacementFilters(company="Gamma Fin"))["records"][0]
    assert rec["location"] == NOT_SPECIFIED
    assert rec["stipend_or_ctc"] == NOT_SPECIFIED
    assert rec["application_url"] == "not provided"
    assert rec["deadline_status"] == "open"


def test_limit_and_total(small):
    result = small.search(PlacementFilters(limit=2))
    assert result["returned"] == 2
    assert result["total_matches"] == 4


def test_no_match_returns_note(small):
    result = small.search(PlacementFilters(role_keywords="blockchain"))
    assert result["total_matches"] == 0
    assert "Do not suggest" in result["note"]


def test_company_details_partial_and_suggestions(small):
    assert small.company_details("alpha")["match_type"] == "partial"
    none = small.company_details("Delta Visoin")
    assert none["match_type"] == "none"
    assert none["records"] == []
    assert none["suggestions"] == ["Delta Vision"]
    assert "do not provide details from memory" in none["note"]


def test_company_details_short_query_needs_exact_match(small):
    assert small.company_details("ab")["match_type"] == "none"


# ---------- validation and reload ----------

@pytest.mark.parametrize("bad, expected", [
    (record(minimum_cgpa=75), "less than or equal to 10"),
    (record(eligible_batches=["27"]), "4-digit years"),
    (record(verified=True), "cannot be marked verified"),
    (record(job_type="contract"), "internship"),
    (record(source=""), "at least 3 characters"),
    (record(unexpected="x"), "Extra inputs"),
])
def test_invalid_records_are_rejected(tmp_path, bad, expected):
    source = JsonDataSource(write_dataset(tmp_path / "p.json", [bad]), PlacementDataset, "placement records")
    with pytest.raises(KnowledgeUnavailableError):
        source.get()
    assert expected in source.last_error


def test_verified_record_with_real_source_is_allowed(tmp_path):
    good = record(verified=True, source="T&P cell notice no. 12, 2026-12-10")
    service = service_for(write_dataset(tmp_path / "p.json", [good]))
    result = service.search(PlacementFilters(verified_only=True))
    assert result["total_matches"] == 1
    assert result["records"][0]["verification_label"].startswith("Verified")


def test_duplicate_ids_rejected(tmp_path):
    source = JsonDataSource(write_dataset(tmp_path / "p.json", [record(), record()]), PlacementDataset, "x")
    with pytest.raises(KnowledgeUnavailableError):
        source.get()
    assert "Duplicate" in source.last_error


def test_bad_json_and_missing_file(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    source = JsonDataSource(bad, PlacementDataset, "placement records")
    with pytest.raises(KnowledgeUnavailableError):
        source.get()
    assert "invalid JSON" in source.last_error

    missing = service_for(tmp_path / "missing.json")
    assert missing.record_count() is None


def bump_mtime(path: Path, seconds: int) -> None:
    stat = path.stat()
    os.utime(path, (stat.st_atime, stat.st_mtime + seconds))


def test_file_changes_are_picked_up_without_restart(tmp_path):
    path = write_dataset(tmp_path / "p.json", [record()])
    service = service_for(path)
    assert service.record_count() == 1

    write_dataset(path, [record(), record(id="rec-two")])
    bump_mtime(path, 5)
    assert service.record_count() == 2


def test_broken_edit_keeps_last_valid_version(tmp_path):
    path = write_dataset(tmp_path / "p.json", [record()])
    service = service_for(path)
    assert service.record_count() == 1

    path.write_text('{"records": [ broken', encoding="utf-8")
    bump_mtime(path, 5)
    assert service.record_count() == 1  # still serving the good copy
    assert "invalid JSON" in service.source.last_error

    write_dataset(path, [record(), record(id="rec-two")])
    bump_mtime(path, 10)
    assert service.record_count() == 2
    assert service.source.last_error is None


# ---------- text helpers ----------

def test_token_set_and_compact():
    assert token_set("AI/ML Interns") == {"ai", "ml", "intern"}
    assert token_set("opportunities") == {"opportunity"}
    assert "ai" not in token_set("Chennai")
    assert token_set("C++ and C#") >= {"c++", "c#"}
    assert compact("Node.js") == "nodejs"
    assert compact("Machine Learning") == "machinelearning"
    assert compact(None) == ""
