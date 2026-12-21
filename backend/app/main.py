"""CampusConnect FastAPI application.

`create_app()` builds the app in one place:
  1. settings     -> attached to app.state, so tests can inject their own
  2. database     -> engine + session factory on app.state; tables created at startup (lifespan)
     knowledge    -> placement/FAQ services over validated JSON files, plus the agent's tools
  3. error handlers -> one consistent JSON error shape
  4. API routers  -> everything under /api
  5. frontend     -> index.html at "/", assets under /static (same origin, so no CORS needed)

Keeping assets under /static (not mounted at "/") means the file server never swallows API
paths. For example, `GET /api/chat` correctly returns 405 instead of a misleading 404.

Run from the project root:
    .venv\\Scripts\\python -m uvicorn app.main:app --app-dir backend --reload
"""

import hashlib
import logging
import mimetypes
import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api import chat, config, health, knowledge, stt, tickets
from app.core.config import FRONTEND_DIR, Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.saved_config import SavedConfig
from app.database.session import create_db_engine, create_session_factory, init_db
from app.schemas.knowledge import FaqDataset, PlacementDataset
from app.services.data_source import JsonDataSource
from app.services.faq_service import FaqService
from app.services.gmail import GmailManager
from app.services.llm import create_llm_provider
from app.services.notifications import NotificationService
from app.services.placement_service import PlacementService
from app.services.prompt_builder import load_system_template
from app.services.session_store import SessionStore
from app.services.stt import create_stt_service
from app.tools.knowledge_tools import register_knowledge_tools
from app.tools.registry import ToolRegistry
from app.tools.ticket_tools import register_ticket_tools

logger = logging.getLogger("campusconnect")

# On Windows, Python reads MIME types from the registry, which can map .js to text/plain.
# Browsers refuse to run ES modules served as text/plain, so set the correct types explicitly.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")

# The page and its scripts are re-checked by the browser on every load: an unchanged file costs a
# quick 304, and an updated app.js is never replaced by an old cached copy. Without this header,
# browsers may keep using a cached script for hours after it changed.
NO_CACHE = {"Cache-Control": "no-cache"}

# The page links its files as /static/v-<version>/..., and the version changes whenever a frontend
# file changes. Copies a browser cached earlier (for example before NO_CACHE was sent, which it may
# keep using for hours without asking the server) are then never run with a newer page: the page
# asks for new URLs. The scripts' relative imports (./conversation.js) inherit the versioned folder.
VERSION_FOLDER = re.compile(r"v-[0-9a-f]{12}")


def frontend_version(directory: Path) -> str:
    """A short hash of the frontend files' names and contents."""
    digest = hashlib.sha256()
    for file in sorted(directory.rglob("*")):
        if file.is_file():
            digest.update(file.relative_to(directory).as_posix().encode())
            digest.update(file.read_bytes())
    return digest.hexdigest()[:12]


class FrontendFiles(StaticFiles):
    """StaticFiles that sends NO_CACHE with every file and ignores the version folder:
    /static/v-<version>/js/app.js serves js/app.js."""

    def get_path(self, scope) -> str:
        path = super().get_path(scope)
        folder, sep, rest = path.partition(os.sep)
        return rest if sep and VERSION_FOLDER.fullmatch(folder) else path

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers.update(NO_CACHE)
        return response


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Startup: create the database tables and load the knowledge files.
    Shutdown: close DB, LLM and STT HTTP connections."""
    engine = app.state.engine
    init_db(engine)
    logger.info("Database ready (%s: %s)", engine.url.get_backend_name(), engine.url.database or "in-memory")
    # Warm-load the knowledge files so a broken file shows up in the startup log, not on the first question.
    logger.info(
        "Knowledge base: %s placement records, %s FAQs",
        app.state.placements.record_count(), app.state.faqs.count(),
    )
    yield
    engine.dispose()
    for client in (app.state.llm, app.state.stt, app.state.gmail):
        close = getattr(client, "close", None)
        if callable(close):
            close()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title="CampusConnect API",
        version=__version__,
        description="Multilingual AI campus helpdesk voice agent.",
        docs_url="/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    # Creating an engine does not open the database yet; that happens at startup in lifespan().
    app.state.engine = create_db_engine(settings.database_url)
    app.state.session_factory = create_session_factory(app.state.engine)

    # Agent building blocks. The LLM client makes no network call until the first chat message.
    app.state.llm = create_llm_provider(settings)
    app.state.placements = PlacementService(
        JsonDataSource(settings.placement_data_file, PlacementDataset, "placement records")
    )
    app.state.faqs = FaqService(JsonDataSource(settings.faq_data_file, FaqDataset, "placement FAQs"))
    app.state.tool_registry = ToolRegistry()
    register_knowledge_tools(app.state.tool_registry, app.state.placements, app.state.faqs)
    # Notification emails (pass 6, Stage 3): Gmail set up from saved settings, then .env. The ticket
    # API and the agent's ticket tools get the same notifier, so every new ticket sends the same emails.
    app.state.saved_config = SavedConfig(settings.saved_config_file)
    app.state.gmail = GmailManager(settings, app.state.saved_config)
    app.state.notifications = NotificationService(app.state.session_factory, app.state.gmail)
    register_ticket_tools(app.state.tool_registry, app.state.session_factory, settings.allowed_email_domain_list,
                          notifier=app.state.notifications)
    app.state.sessions = SessionStore()
    app.state.stt = create_stt_service(settings)  # server-side transcription; unused in browser mode
    app.state.system_template = load_system_template()

    register_exception_handlers(app)
    app.include_router(health.router, prefix="/api")
    app.include_router(chat.router, prefix="/api")
    app.include_router(tickets.router, prefix="/api")
    app.include_router(knowledge.router, prefix="/api")
    app.include_router(stt.router, prefix="/api")
    app.include_router(config.router, prefix="/api")

    if FRONTEND_DIR.is_dir():
        app.mount("/static", FrontendFiles(directory=FRONTEND_DIR), name="static")
        index_file = FRONTEND_DIR / "index.html"

        @app.get("/", include_in_schema=False)
        def index() -> HTMLResponse:
            page = index_file.read_text(encoding="utf-8")
            page = page.replace('"/static/', f'"/static/v-{frontend_version(FRONTEND_DIR)}/')
            return HTMLResponse(page, headers=NO_CACHE)
    else:
        logger.warning("Frontend directory not found at %s; serving the API only.", FRONTEND_DIR)

    logger.info(
        "CampusConnect %s ready (env=%s, llm=%s, model=%s, llm_ready=%s, stt=%s, stt_ready=%s)",
        __version__, settings.app_env, settings.llm_provider, settings.llm_model or "-",
        settings.llm_ready, settings.stt_provider, settings.stt_ready,
    )
    for warning in settings.config_warnings():
        logger.warning("Config: %s", warning)
    logger.info("Gmail notifications: %s", app.state.gmail.describe())
    return app


app = create_app()
