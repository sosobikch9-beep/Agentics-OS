"""Logging configuration.

Text logs remain the default for local development. ``AGENTICS_LOG_FORMAT=json``
(or ``AGENTICS_ENV=production``) emits one JSON object per line so container and
cloud log collectors can parse level, logger, request id and message.

A request id is carried in a context variable so any log written while handling
a request can include it without threading it through every function.
"""

from __future__ import annotations

import contextvars
import json
import logging
import sys
from datetime import datetime, timezone

REQUEST_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar("agentics_request_id", default=None)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "time": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        request_id = REQUEST_ID.get()
        if request_id:
            payload["request_id"] = request_id
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        for key in ("method", "path", "status_code", "duration_ms", "client"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        return json.dumps(payload, ensure_ascii=True)


def configure_logging(fmt: str = "text", level: str = "INFO") -> None:
    root = logging.getLogger()
    if getattr(root, "_agentics_configured", False):
        return
    handler = logging.StreamHandler(sys.stdout)
    if fmt.lower() == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
        )
    root.handlers = [handler]
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    root._agentics_configured = True  # type: ignore[attr-defined]


__all__ = ["REQUEST_ID", "JsonFormatter", "configure_logging"]
