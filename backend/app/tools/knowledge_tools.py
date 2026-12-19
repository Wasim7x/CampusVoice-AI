"""Read-only knowledge tools: placement search, company details, FAQ search.

Each tool is a thin adapter: a Pydantic model validates the LLM's arguments, then a service does
the work. The tools never write anything, and the LLM cannot reach the data except through them.

The argument models are lenient about common LLM formatting quirks (batch sent as the number
2027, skills sent as "Python, SQL", empty strings for unused filters) but strict about meaning
(CGPA 0-10, batch must be a year, unknown fields are rejected).
"""

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.faq_service import FaqService
from app.services.placement_service import PlacementFilters, PlacementService
from app.tools.registry import Tool, ToolContext, ToolRegistry

RULES_FILE = Path(__file__).resolve().parent.parent / "prompts" / "knowledge_rules.md"


def _blank_to_none(value: Any) -> Any:
    return None if isinstance(value, str) and not value.strip() else value


class SearchPlacementArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Descriptions are kept short: every one is sent with every LLM call.
    company: str | None = Field(None, max_length=120, description="Company name or part of it.")
    role_keywords: str | None = Field(
        None, max_length=100, description="Role or field keywords in English, e.g. 'AI', 'data analyst', 'backend'.",
    )
    job_type: Literal["internship", "full_time"] | None = Field(None, description="full_time includes fresher jobs.")
    batch: str | None = Field(None, description="Graduation year, e.g. '2027'.")
    student_cgpa: float | None = Field(
        None, ge=0, le=10, description="The student's CGPA: keeps opportunities whose minimum they meet."
    )
    skills: list[str] = Field(
        default_factory=list, max_length=10, description="Required skills in English, e.g. ['Python']."
    )
    location: str | None = Field(None, max_length=80, description="City, or 'Remote'.")
    verified_only: bool = Field(False, description="Only officially verified records.")
    has_deadline: bool = Field(False, description="Only records with a deadline.")
    include_closed: bool = Field(False, description="Include records whose deadline has passed.")
    limit: int = Field(5, ge=1, le=10)

    @field_validator("company", "role_keywords", "location", "job_type", mode="before")
    @classmethod
    def blank_strings_mean_no_filter(cls, value: Any) -> Any:
        return _blank_to_none(value)

    @field_validator("batch", mode="before")
    @classmethod
    def normalize_batch(cls, value: Any) -> Any:
        value = _blank_to_none(value)
        if isinstance(value, int):
            value = str(value)
        if isinstance(value, str):
            value = value.strip()
            if not (len(value) == 4 and value.isdigit() and value.startswith("20")):
                raise ValueError("Batch must be a 4-digit graduation year such as '2027'.")
        return value

    @field_validator("skills", mode="before")
    @classmethod
    def split_skill_string(cls, value: Any) -> Any:
        """Accept ['Python', 'SQL'], 'Python, SQL' or ['Python,SQL'] (the last comes from URL query strings)."""
        if value is None:
            return []
        if isinstance(value, str):
            value = [value]
        if isinstance(value, list) and all(isinstance(v, str) for v in value):
            return [s.strip() for item in value for s in item.split(",") if s.strip()]
        return value


class CompanyDetailsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company: str = Field(min_length=2, max_length=120, description="The company name the student mentioned.")


class FaqSearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(
        min_length=2, max_length=200, description="Short English keywords, e.g. 'documents placement registration'.",
    )


# ---------- smaller views of the results, for the model ----------
#
# The page gets the full result (its Sources list shows each record's source and date). The model
# gets less, for two reasons: Groq's free plan allows 8,000 tokens a minute and every call resends
# the conversation, and a list of names is what a "which internships are there?" answer needs.
# The details come from get_company_details when the student asks about one opportunity.

# The honesty fields (verified, verification_label and the dataset notice) always reach the model.
_LIST_FIELDS = ("id", "company", "role", "job_type", "eligible_batches", "minimum_cgpa", "deadline_status",
                "verified", "verification_label")
_EARLIER = "Names only, from an earlier turn. Call the tool again before giving any detail."


def search_list_view(data: dict[str, Any]) -> dict[str, Any]:
    """A search result as a short list: enough to name each match, not to describe it."""
    view = {k: v for k, v in data.items() if k != "records"}
    view["records"] = [{k: r[k] for k in _LIST_FIELDS if k in r} for r in data.get("records", [])]
    view["details"] = "Short list only. Call get_company_details for a record's full details."
    return view


def records_history_view(data: dict[str, Any]) -> dict[str, Any]:
    """What later turns keep of a placement result: which records it named."""
    return {
        "earlier_result_summary": _EARLIER,
        "total_matches": data.get("total_matches", len(data.get("records", []))),
        "records": [{"company": r.get("company"), "role": r.get("role")} for r in data.get("records", [])],
    }


def faq_history_view(data: dict[str, Any]) -> dict[str, Any]:
    return {"earlier_result_summary": _EARLIER, "questions": [m.get("question") for m in data.get("matches", [])]}


def register_knowledge_tools(registry: ToolRegistry, placements: PlacementService, faqs: FaqService) -> None:
    def search_placements(args: SearchPlacementArgs, context: ToolContext) -> dict[str, Any]:
        filters = PlacementFilters(**args.model_dump())
        return placements.search(filters)

    def company_details(args: CompanyDetailsArgs, context: ToolContext) -> dict[str, Any]:
        return placements.company_details(args.company)

    def search_faqs(args: FaqSearchArgs, context: ToolContext) -> dict[str, Any]:
        return faqs.search(args.query)

    registry.register(Tool(
        name="search_placement_records",
        description=(
            "Search placement records (internships and jobs) by role, job type, batch, CGPA, skills, company, "
            "location, verification or deadline. Returns a short list of matches."
        ),
        args_model=SearchPlacementArgs,
        handler=search_placements,
        prompt_hint="list matching opportunities (short list).",
        llm_view=search_list_view,
        history_view=records_history_view,
    ))
    registry.register(Tool(
        name="get_company_details",
        description="Full placement records for one company: eligibility, CGPA, skills, location, stipend, deadline, link, source.",
        args_model=CompanyDetailsArgs,
        handler=company_details,
        prompt_hint="full details of one company's opportunity.",
        history_view=records_history_view,
    ))
    registry.register(Tool(
        name="search_faqs",
        description="Search general placement FAQs (documents, registration, backlogs, PPO, resume tips).",
        args_model=FaqSearchArgs,
        handler=search_faqs,
        prompt_hint="answer general placement questions.",
        history_view=faq_history_view,
    ))
    registry.add_guidance(RULES_FILE.read_text(encoding="utf-8").strip())
