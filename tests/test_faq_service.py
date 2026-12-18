"""FAQ keyword search on the shipped general-guidance FAQs."""

import pytest

from app.core.config import DATA_DIR
from app.schemas.knowledge import FaqDataset
from app.services.data_source import JsonDataSource
from app.services.faq_service import FAQ_LABEL, FaqService


@pytest.fixture
def faqs() -> FaqService:
    return FaqService(JsonDataSource(DATA_DIR / "faqs.json", FaqDataset, "placement FAQs"))


def top_id(result: dict) -> str | None:
    return result["matches"][0]["id"] if result["matches"] else None


def test_shipped_faqs_are_general_guidance_only(faqs):
    dataset = faqs.source.get()
    assert faqs.count() == 10
    for faq in dataset.faqs:
        assert faq.verified is False, faq.id
        assert "DEMO" in faq.source.upper(), faq.id


@pytest.mark.parametrize("query, expected", [
    ("documents for placement registration", "faq-documents"),
    ("which papers do I need", "faq-documents"),
    ("how to register for a drive", "faq-register-drive"),
    ("backlogs", "faq-backlogs"),
    ("what is a PPO", "faq-ppo"),
    ("resume tips", "faq-resume"),
])
def test_queries_find_the_right_faq(faqs, query, expected):
    assert top_id(faqs.search(query)) == expected


def test_results_are_labelled_as_general_guidance(faqs):
    match = faqs.search("documents")["matches"][0]
    assert match["verification_label"] == FAQ_LABEL
    assert match["verified"] is False
    assert match["last_updated"] == "2026-12-18"


def test_unrelated_or_stopword_only_query_finds_nothing(faqs):
    for query in ["hostel mess timings", "what is the placement in college"]:
        result = faqs.search(query)
        assert result["matches"] == []
        assert "do not answer from memory" in result["note"]


def test_limit(faqs):
    assert len(faqs.search("placement documents resume registration interview", limit=2)["matches"]) <= 2
