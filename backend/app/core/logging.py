"""Logging setup.

Logs record what happened (endpoint, status, timings, provider errors). They must never record
API keys or full personal data. Stage 2 adds masking helpers for emails before anything personal
can reach a log line.
"""

import logging


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("campusconnect").setLevel(level)
