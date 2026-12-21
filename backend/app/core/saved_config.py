"""Settings saved through the app, kept apart from .env (pass 6).

One JSON file, `instance/campusconnect.json` by default (SAVED_CONFIG_FILE), outside the code and
git-ignored. It holds sections such as "gmail" (the refresh token saved when Gmail is connected).
Values here take priority over .env; .env itself is never written (pass 6 brief, Feature 4).

Protection: the file is written atomically (a temporary file, then a rename) and created readable
by its owner only (mode 600) on Linux and macOS. On Windows that mode has no effect: the file is
protected by the folder's permissions (the user's own account by default). It is not encrypted: a
key to decrypt it would have to sit on the same disk, which would add little (Stage 1 decision).

Nothing from this file is ever sent to the browser or written to a log.
"""

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger("campusconnect.config")


class SavedConfig:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def read(self) -> dict[str, Any]:
        """Everything saved, or {} when there is no file (or it can't be used)."""
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError as exc:
            logger.warning("Saved settings could not be read (%s); using .env only", type(exc).__name__)
            return {}
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            logger.warning("Saved settings file is not valid JSON; using .env only")
            return {}
        return data if isinstance(data, dict) else {}

    def section(self, name: str) -> dict[str, Any]:
        value = self.read().get(name)
        return value if isinstance(value, dict) else {}

    def update_section(self, name: str, values: dict[str, Any]) -> None:
        """Merge `values` into one section; a value of None removes that key."""
        with self._lock:
            data = self.read()
            section = dict(data.get(name) or {})
            for key, value in values.items():
                if value is None:
                    section.pop(key, None)
                else:
                    section[key] = value
            data[name] = section
            self._write(data)

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(data, file, indent=2)
        os.replace(temporary, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:  # pragma: no cover - not every file system supports it
            pass
