import tempfile
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def make_settings(**overrides) -> Settings:
    """Test settings that ignore the developer's real .env file.

    The default database is in-memory SQLite, so tests never touch data/campusconnect.db and every
    app instance starts empty. Tests that need a real file (e.g. restart persistence) pass their own.
    Settings saved through the app point at a file that doesn't exist, never at instance/: once the
    developer connects Gmail, tests must not find that account and send real emails.
    """
    values = {"app_env": "test", "llm_provider": "mock", "stt_provider": "browser", "database_url": "sqlite://",
              "saved_config_file": Path(tempfile.gettempdir()) / f"campusconnect-test-{uuid.uuid4().hex}.json"}
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def client() -> TestClient:
    with TestClient(create_app(make_settings())) as test_client:
        yield test_client
