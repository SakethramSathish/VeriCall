"""Structured JSON logging with automatic secret/PII redaction."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

from backend.app.core.security import redact_dict, redact_text


class JsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON with safe redaction."""

    _EXTRA_FIELDS = (
        "request_id",
        "workspace_id",
        "event_id",
        "call_id",
        "run_id",
        "worker_id",
        "rule_id",
        "error_code",
    )

    def format(self, record: logging.LogRecord) -> str:
        msg, _ = redact_text(record.getMessage())
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": msg,
        }
        for field in self._EXTRA_FIELDS:
            val = getattr(record, field, None)
            if val is not None:
                payload[field] = val
        extra_data = getattr(record, "extra_data", None)
        if isinstance(extra_data, dict):
            payload["data"] = redact_dict(extra_data)
        if record.exc_info:
            exc_text = self.formatException(record.exc_info)
            redacted_exc, _ = redact_text(exc_text)
            payload["exception"] = redacted_exc
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    """Configure root logger for structured JSON output."""
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.handlers = [handler]


def get_logger(name: str) -> logging.Logger:
    """Return a module logger."""
    return logging.getLogger(name)
