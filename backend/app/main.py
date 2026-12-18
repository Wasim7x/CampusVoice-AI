"""CampusConnect FastAPI application.

`create_app()` builds the app in one place:
  1. settings     -> attached to app.state, so tests can inject their own
  2. error handlers -> one consistent JSON error shape
  3. API routers  -> everything under /api
  4. frontend     -> index.html at "/", assets under /static (same origin, so no CORS needed)

Keeping assets under /static (not mounted at "/") means the file server never swallows API
paths. For example, `GET /api/chat` correctly returns 405 instead of a misleading 404.

Run from the project root:
    .venv\\Scripts\\python -m uvicorn app.main:app --app-dir backend --reload
"""

import logging
import mimetypes

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api import chat, health
from app.core.config import FRONTEND_DIR, Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging

logger = logging.getLogger("campusconnect")

# On Windows, Python reads MIME types from the registry, which can map .js to text/plain.
# Browsers refuse to run ES modules served as text/plain, so set the correct types explicitly.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title="CampusConnect API",
        version=__version__,
        description="Multilingual AI campus helpdesk voice agent.",
        docs_url="/docs",
        redoc_url=None,
    )
    app.state.settings = settings

    register_exception_handlers(app)
    app.include_router(health.router, prefix="/api")
    app.include_router(chat.router, prefix="/api")

    if FRONTEND_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
        index_file = FRONTEND_DIR / "index.html"

        @app.get("/", include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(index_file)
    else:
        logger.warning("Frontend directory not found at %s; serving the API only.", FRONTEND_DIR)

    logger.info(
        "CampusConnect %s ready (env=%s, llm=%s, stt=%s)",
        __version__, settings.app_env, settings.llm_provider, settings.stt_provider,
    )
    for warning in settings.config_warnings():
        logger.warning("Config: %s", warning)
    return app


app = create_app()
