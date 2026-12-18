"""Read-only placement and FAQ endpoints.

These call the same services and validate with the same argument models as the agent's tools, so
what you see here is exactly what the AI receives. They let a developer (or a reviewer without an
API key) test retrieval directly in the browser or in /docs. Nothing here writes data.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Path, Query, Request

from app.services.placement_service import PlacementFilters
from app.tools.knowledge_tools import FaqSearchArgs, SearchPlacementArgs

router = APIRouter(tags=["knowledge"])


@router.get("/placements")
def search_placements(request: Request, filters: Annotated[SearchPlacementArgs, Query()]) -> dict[str, Any]:
    """Search placement records. Example: /api/placements?role_keywords=AI&job_type=internship&batch=2027"""
    return request.app.state.placements.search(PlacementFilters(**filters.model_dump()))


@router.get("/placements/company/{company}")
def company_details(
    request: Request, company: Annotated[str, Path(min_length=2, max_length=120)]
) -> dict[str, Any]:
    """Every record for one company, or 'none' with close-name suggestions."""
    return request.app.state.placements.company_details(company)


@router.get("/faqs")
def search_faqs(request: Request, params: Annotated[FaqSearchArgs, Query()]) -> dict[str, Any]:
    """Search the general-guidance FAQs. Example: /api/faqs?query=documents for registration"""
    return request.app.state.faqs.search(params.query)
