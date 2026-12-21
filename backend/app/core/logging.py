"""Logging setup.

Logs record what happened (endpoint, status, timings, provider errors). They must never record
API keys or full personal data. Stage 2 adds masking helpers for emails before anything personal
can reach a log line.
"""

import logging
import re

# Google sends the browser back to /api/config/gmail/callback?code=...; uvicorn's access log would
# print that one-time code. It is useless without this server's PKCE secret and client secret, and
# is spent at once, but it still doesn't belong in a log.
_OAUTH_CODE = re.compile(r"([?&]code=)[^&\s]+")


class RedactOAuthCode(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and any(isinstance(a, str) and "code=" in a for a in record.args):
            record.args = tuple(_OAUTH_CODE.sub(r"\1[redacted]", a) if isinstance(a, str) else a for a in record.args)
        return True


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("campusconnect").setLevel(level)
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, RedactOAuthCode) for f in access.filters):
        access.addFilter(RedactOAuthCode())
