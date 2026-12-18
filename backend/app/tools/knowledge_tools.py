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

    company: str | None = Field(None, max_length=120, description="Company name or part of it.")
    role_keywords: str | None = Field(
        None, max_length=100,
        description="English keywords for the role or field, e.g. 'AI', 'data analyst', 'backend', 'fresher'. "
                    "Translate Hindi/Hinglish into English.",
    )
    job_type: Literal["internship", "full_time"] | None = Field(
        None, description="'internship', or 'full_time' for jobs (including fresher jobs)."
    )
    batch: str | None = Field(None, description="Graduation year (batch), e.g. '2027'.")
    student_cgpa: float | None = Field(
        None, ge=0, le=10, description="The student's own CGPA; keeps only opportunities whose minimum they meet."
    )
    skills: list[str] = Field(
        default_factory=list, max_length=10,
        description="Skills the opportunity should require, in English, e.g. ['Python', 'SQL'].",
    )
    location: str | None = Field(None, max_length=80, description="City, or 'Remote'.")
    verified_only: bool = Field(False, description="Only records verified from an official source.")
    has_deadline: bool = Field(False, description="Only records that state an application deadline.")
    include_closed: bool = Field(False, description="Also include records whose deadline has already passed.")
    limit: int = Field(5, ge=1, le=10, description="Maximum number of records to return.")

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
        min_length=2, max_length=200,
        description="The question as short English keywords, e.g. 'documents placement registration'.",
    )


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
            "Search the placement records database (internships and jobs) by role keywords, job type, "
            "graduation batch, the student's CGPA, required skills, company, location, verification "
            "status or deadline. Returns matching records with source, last-updated date and verification label."
        ),
        args_model=SearchPlacementArgs,
        handler=search_placements,
        prompt_hint="find placement opportunities using filters (role, batch, CGPA, skills, company, location, deadline, verified).",
    ))
    registry.register(Tool(
        name="get_company_details",
        description="Get every placement record for one company: role, eligibility, CGPA, skills, deadline, source.",
        args_model=CompanyDetailsArgs,
        handler=company_details,
        prompt_hint="get the stored details for a specific company.",
    ))
    registry.register(Tool(
        name="search_faqs",
        description="Search general placement FAQs (documents, registration process, backlogs, PPO, resume tips).",
        args_model=FaqSearchArgs,
        handler=search_faqs,
        prompt_hint="answer general placement questions from the FAQ list.",
    ))
    registry.add_guidance(RULES_FILE.read_text(encoding="utf-8").strip())
