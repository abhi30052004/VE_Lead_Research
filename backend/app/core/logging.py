from __future__ import annotations

import contextvars
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

from app.core.config import get_settings

request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
job_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("job_id", default="-")

_SECRET_PATTERNS = [
    re.compile(r"(gsk_[A-Za-z0-9_\-]{10,})"),
    re.compile(r"(tvly-[A-Za-z0-9_\-]{10,})"),
    re.compile(r"(fc-[A-Za-z0-9_\-]{10,})"),
    re.compile(r"(ve_pat_[A-Za-z0-9_\-]{10,})"),
    re.compile(r"(ve_rt_[A-Za-z0-9_\-]{10,})"),
    re.compile(r"(ve_(?:ev|pr)_[A-Za-z0-9_\-]{10,})"),
    re.compile(r"(eyJ[A-Za-z0-9_\-]{6,}\.eyJ[A-Za-z0-9_\-]{6,}\.[A-Za-z0-9_\-]{6,})"),
    re.compile(r"(Bearer\s+)[A-Za-z0-9_\-\.=]{8,}", re.IGNORECASE),
    re.compile(r"((?:api_key|apikey|token|secret|password|authorization)\s*[:=]\s*['\"]?)([^'\"\s,;]+)", re.IGNORECASE),
    re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://)([^:/@\s]+:[^@\s]+)(@)"),
]


def mask_secrets(value: str) -> str:
    """Redact known API key prefixes, credentials, and configured secrets."""
    if not value:
        return value
    masked = value
    for idx, pat in enumerate(_SECRET_PATTERNS):
        if idx in (7, 8):
            masked = pat.sub(r"\1***REDACTED***", masked)
        elif idx == 9:
            masked = pat.sub(r"\1***REDACTED***\3", masked)
        else:
            masked = pat.sub("***REDACTED***", masked)

    settings = get_settings()
    for secret in settings.sensitive_values():
        if secret in masked:
            masked = masked.replace(secret, "***REDACTED***")
    return masked


class JsonFormatter(logging.Formatter):
    """Structured JSON formatter with correlation IDs and secret masking."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id_ctx.get(),
            "job_id": job_id_ctx.get(),
            "message": mask_secrets(record.getMessage()),
        }
        if record.exc_info:
            payload["exception"] = mask_secrets(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str | None = None) -> None:
    """Configure root logger for structured JSON output."""
    settings = get_settings()
    log_level = (level or settings.log_level).upper()
    root = logging.getLogger()
    root.setLevel(log_level)
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root.handlers = [handler]


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
