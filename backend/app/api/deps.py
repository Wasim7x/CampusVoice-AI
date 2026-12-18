"""Shared FastAPI dependencies."""

from fastapi import Request

from app.core.config import Settings


def get_app_settings(request: Request) -> Settings:
    """Settings attached to this app instance.

    Reading settings from `app.state` instead of a global lets each test build an app with its
    own settings (for example, a fake API key) without leaking into other tests.
    """
    return request.app.state.settings
