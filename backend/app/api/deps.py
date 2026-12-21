"""Shared FastAPI dependencies."""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.services.agent import Agent
from app.services.notifications import NotificationService
from app.services.session_store import SessionStore
from app.services.ticket_service import TicketService


def get_app_settings(request: Request) -> Settings:
    """Settings attached to this app instance.

    Reading settings from `app.state` instead of a global lets each test build an app with its
    own settings (for example, a fake API key) without leaking into other tests.
    """
    return request.app.state.settings


def get_db(request: Request) -> Iterator[Session]:
    """One database session per request, always closed afterwards (even if the request fails)."""
    session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()


def get_ticket_service(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> TicketService:
    # The same notifier as the agent's ticket tools: every new ticket sends the same two emails.
    return TicketService(db, allowed_email_domains=settings.allowed_email_domain_list,
                         notifier=request.app.state.notifications)


def get_notifications(request: Request) -> NotificationService:
    return request.app.state.notifications


def get_session_store(request: Request) -> SessionStore:
    return request.app.state.sessions


def get_agent(request: Request) -> Agent:
    """The agent is cheap to build; its long-lived parts (LLM client, tools, prompt) live on app.state."""
    state = request.app.state
    return Agent(llm=state.llm, registry=state.tool_registry, system_template=state.system_template)
