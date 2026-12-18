"""Error-handling foundation.

Every error leaves the API in the same JSON shape, so the frontend needs only one parser:

    {"error": {"code": "validation_error", "message": "Message cannot be empty.", "details": [...]}}

Rules:
- `message` is always safe to show to a student.
- Validation errors never echo the submitted values back. FastAPI's default 422 response
  includes the raw input, which could contain an email address or other personal data.
- Unexpected exceptions are logged with a full traceback on the server, while the client gets a
  generic message with no stack traces or internals.
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


class AppError(Exception):
    """An expected, user-facing failure raised deliberately by our own code."""

    def __init__(self, message: str, *, code: str = "app_error", status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


def error_response(status_code: int, code: str, message: str, details: list | None = None) -> JSONResponse:
    body: dict = {"error": {"code": code, "message": message}}
    if details:
        body["error"]["details"] = details
    return JSONResponse(status_code=status_code, content=body)


def _clean_validation_message(msg: str) -> str:
    # Pydantic prefixes messages from our own validators with "Value error, ".
    msg = msg.removeprefix("Value error, ")
    # Make EmailStr's wording student-friendly (the agent may read this aloud from Stage 5).
    return msg.replace("value is not a valid email address: ", "Please enter a valid email address. ")


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return error_response(exc.status_code, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = []
        for err in exc.errors():
            # loc looks like ("body", "message"); drop the "body"/"query" prefix for readability.
            field = ".".join(str(part) for part in err.get("loc", ())[1:]) or "body"
            details.append({"field": field, "issue": _clean_validation_message(err.get("msg", "Invalid value."))})
        message = details[0]["issue"] if len(details) == 1 else "Some fields are missing or invalid."
        return error_response(422, "validation_error", message, details)

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        messages = {404: "Not found.", 405: "Method not allowed."}
        message = messages.get(exc.status_code, str(exc.detail))
        return error_response(exc.status_code, f"http_{exc.status_code}", message)

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return error_response(500, "internal_error", "Something went wrong on our side. Please try again.")
