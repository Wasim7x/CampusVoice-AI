"""Structured placement search: filters and keyword matching over validated records.

Why not a vector database: placement questions are naturally filters (batch 2027, CGPA 7.2,
requires Python, internship). Exact filters are precise, testable and explainable. With tens of
records, embeddings would add infrastructure and make results *less* exact.

The LLM's only job is to turn the student's words into filters (via the search_placement_records
tool). This service applies them, and the LLM must answer from what comes back.

Every record handed to the LLM carries its source, last-updated date, a verification label and
deadline status, so the answer can be honest about what kind of data it is.
"""

import difflib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from app.schemas.knowledge import PlacementDataset, PlacementRecord
from app.services.data_source import JsonDataSource, KnowledgeUnavailableError
from app.services.text_match import compact, token_set

DEMO_LABEL = "DEMO DATA - not verified, not an official college notice"
VERIFIED_LABEL = "Verified from the stated official source"
NOT_SPECIFIED = "not specified"

# Words that describe the *kind* of opening rather than the field; job_type covers those.
_ROLE_STOPWORDS = {
    "intern", "internship", "job", "role", "opportunity", "position", "opening", "vacancy",
    "company", "for", "and", "the", "in", "of", "a", "an", "to", "with", "any", "show", "find",
    "me", "all", "available", "s",
}


@dataclass
class PlacementFilters:
    company: str | None = None
    role_keywords: str | None = None
    job_type: Literal["internship", "full_time"] | None = None
    batch: str | None = None
    student_cgpa: float | None = None
    skills: list[str] = field(default_factory=list)
    location: str | None = None
    verified_only: bool = False
    has_deadline: bool = False
    include_closed: bool = False
    limit: int = 5

    def applied(self) -> dict[str, Any]:
        defaults = PlacementFilters()
        return {k: v for k, v in vars(self).items() if v != getattr(defaults, k)}


class PlacementService:
    def __init__(self, source: JsonDataSource[PlacementDataset], today: Callable[[], date] = date.today) -> None:
        self.source = source
        self.today = today

    def record_count(self) -> int | None:
        try:
            return len(self.source.get().records)
        except KnowledgeUnavailableError:
            return None

    # ---------- search ----------

    def search(self, filters: PlacementFilters) -> dict[str, Any]:
        dataset = self.source.get()
        today = self.today()
        role_terms = token_set(filters.role_keywords) - _ROLE_STOPWORDS
        skill_terms = {compact(s) for s in filters.skills if compact(s)}
        company_term = compact(filters.company)
        location_term = compact(filters.location)

        scored: list[tuple[int, PlacementRecord]] = []
        closed_hidden = 0
        for record in dataset.records:
            if company_term and company_term not in compact(record.company):
                continue
            if filters.job_type and record.job_type != filters.job_type:
                continue
            if filters.batch and filters.batch not in record.eligible_batches:
                continue
            if (filters.student_cgpa is not None and record.minimum_cgpa is not None
                    and record.minimum_cgpa > filters.student_cgpa):
                continue
            if location_term and location_term not in compact(record.location):
                continue
            if filters.verified_only and not record.verified:
                continue
            if filters.has_deadline and record.deadline is None:
                continue

            score = 0
            if role_terms:
                searchable = token_set(" ".join([record.role, *record.tags, *record.required_skills]))
                hits = len(role_terms & searchable)
                if not hits:
                    continue
                score += hits
            if skill_terms:
                hits = len(skill_terms & {compact(s) for s in record.required_skills})
                if not hits:
                    continue
                score += hits

            if not filters.include_closed and record.deadline and record.deadline < today:
                closed_hidden += 1
                continue
            scored.append((score, record))

        # Best keyword/skill match first, then the soonest deadline, then company name.
        scored.sort(key=lambda item: (-item[0], item[1].deadline or date.max, item[1].company.lower()))
        top = [record for _, record in scored[: filters.limit]]

        result: dict[str, Any] = {
            "dataset_notice": dataset.dataset_notice,
            "filters_applied": filters.applied(),
            "total_matches": len(scored),
            "returned": len(top),
            "records": [self.describe(r, today) for r in top],
            "closed_records_hidden": closed_hidden,
            "verified_records_in_dataset": sum(1 for r in dataset.records if r.verified),
        }
        if not scored:
            result["note"] = "No records matched these filters. Do not suggest opportunities that were not returned."
        return result

    # ---------- one company ----------

    def company_details(self, company: str) -> dict[str, Any]:
        dataset = self.source.get()
        today = self.today()
        target = compact(company)

        matches = [r for r in dataset.records if compact(r.company) == target]
        match_type = "exact"
        if not matches and len(target) >= 3:
            matches = [r for r in dataset.records if target in compact(r.company) or compact(r.company) in target]
            match_type = "partial"
        result: dict[str, Any] = {"dataset_notice": dataset.dataset_notice, "query": company}

        if matches:
            companies = sorted({r.company for r in matches})
            result.update(match_type=match_type, companies_matched=companies,
                          records=[self.describe(r, today) for r in matches])
            if len(companies) > 1:
                result["note"] = "Several companies match. Ask the student which one they mean."
            return result

        names = sorted({r.company for r in dataset.records})
        lowered = {n.lower(): n for n in names}
        close = difflib.get_close_matches(company.lower(), list(lowered), n=3, cutoff=0.5)
        result.update(match_type="none", companies_matched=[], records=[],
                      suggestions=[lowered[c] for c in close],
                      note="No record for this company. Say so; do not provide details from memory.")
        return result

    # ---------- formatting ----------

    @staticmethod
    def describe(record: PlacementRecord, today: date) -> dict[str, Any]:
        if record.deadline is None:
            deadline_status = NOT_SPECIFIED
        else:
            deadline_status = "closed" if record.deadline < today else "open"
        described: dict[str, Any] = {
            "id": record.id,
            "company": record.company,
            "role": record.role,
            "job_type": "internship" if record.job_type == "internship" else "full-time",
            "eligible_batches": record.eligible_batches,
            "minimum_cgpa": record.minimum_cgpa if record.minimum_cgpa is not None else NOT_SPECIFIED,
            "required_skills": record.required_skills or NOT_SPECIFIED,
            "location": record.location or NOT_SPECIFIED,
            "stipend_or_ctc": record.stipend_or_ctc or NOT_SPECIFIED,
            "deadline": record.deadline.isoformat() if record.deadline else NOT_SPECIFIED,
            "deadline_status": deadline_status,
            "application_url": str(record.application_url) if record.application_url else "not provided",
            "source": record.source,
            "last_updated": record.last_updated.isoformat(),
            "verified": record.verified,
            "verification_label": VERIFIED_LABEL if record.verified else DEMO_LABEL,
        }
        if record.notes:
            described["notes"] = record.notes
        return described
