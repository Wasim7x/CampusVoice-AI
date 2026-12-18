"""Loads a JSON knowledge file, validates it, and reloads it automatically when it changes.

This answers "how do you add placement notices without changing code?": edit
data/placement_records.json (or run scripts/validate_data.py first), and the next search sees the
change. There is no restart and no code change.

Safety:
- every load is validated against a Pydantic schema;
- if an edited file is invalid (bad JSON, missing source, CGPA of 75...), the error is logged and
  the last valid version keeps being served, so a typo never takes the assistant offline;
- if no valid version has ever loaded, callers get KnowledgeUnavailableError, and the agent tells
  the student the information is unavailable instead of guessing.
"""

import json
import logging
import threading
from pathlib import Path
from typing import Generic, TypeVar

from pydantic import BaseModel, ValidationError

from app.core.errors import AppError

logger = logging.getLogger("campusconnect.knowledge")

T = TypeVar("T", bound=BaseModel)


class KnowledgeUnavailableError(AppError):
    def __init__(self, label: str) -> None:
        super().__init__(
            f"The {label} are not available right now. Please try again later or contact the Training & Placement cell.",
            code="knowledge_unavailable",
            status_code=503,
        )


class JsonDataSource(Generic[T]):
    def __init__(self, path: Path, model: type[T], label: str) -> None:
        self.path = Path(path)
        self.model = model
        self.label = label
        self.last_error: str | None = None
        self._data: T | None = None
        self._loaded_mtime: float | None = None
        self._lock = threading.Lock()

    def get(self) -> T:
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            mtime = None
            if self._data is None:
                self.last_error = f"File not found: {self.path.name}"
                logger.error("Cannot load %s: %s", self.label, self.last_error)
        if mtime is not None and mtime != self._loaded_mtime:
            with self._lock:
                if mtime != self._loaded_mtime:
                    self._load(mtime)
        if self._data is None:
            raise KnowledgeUnavailableError(self.label)
        return self._data

    def _load(self, mtime: float) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            data = self.model.model_validate(raw)
        except (OSError, ValueError, ValidationError) as exc:  # JSONDecodeError and ValidationError are ValueErrors
            self.last_error = _summarize(exc)
            kept = "keeping the previous valid version" if self._data is not None else "no valid data loaded"
            logger.error("Invalid %s file %s (%s): %s", self.label, self.path.name, kept, self.last_error)
        else:
            self._data = data
            self.last_error = None
            logger.info("Loaded %s from %s", self.label, self.path.name)
        # Remember this version even if it was invalid, so a broken file is not re-parsed on every request.
        self._loaded_mtime = mtime


def _summarize(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        parts = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg'].removeprefix('Value error, ')}" for e in exc.errors()[:5]]
        more = f" (+{exc.error_count() - 5} more)" if exc.error_count() > 5 else ""
        return "; ".join(parts) + more
    if isinstance(exc, json.JSONDecodeError):
        return f"invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}"
    return f"{type(exc).__name__}: {exc}"
