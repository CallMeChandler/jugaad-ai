"""Structured, redacted logging and request correlation.

Policy (docs/QA_SECURITY.md): never log transcripts, screenshots, documents, raw
audio, prompts, access tokens or secrets. Loggers here accept only keyword fields;
fields whose names suggest content or secrets are replaced with `[redacted]`.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from contextvars import ContextVar
from typing import Any

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

_REDACT_KEYS = (
    "text",
    "content",
    "transcript",
    "prompt",
    "answer",
    "token",
    "ticket",
    "secret",
    "password",
    "authorization",
    "api_key",
    "key",
    "audio",
    "image",
    "document",
    "body",
    "email",
)


def _redact(fields: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in fields.items():
        lowered = k.lower()
        if any(marker in lowered for marker in _REDACT_KEYS) and not lowered.endswith(
            ("_id", "_ids", "_count", "_ms", "_bytes", "_len")
        ):
            out[k] = "[redacted]"
        elif isinstance(v, str | int | float | bool) or v is None:
            out[k] = v
        else:
            out[k] = type(v).__name__
    return out


class StructuredLogger:
    def __init__(self, name: str) -> None:
        self._logger = logging.getLogger(f"jugaad.{name}")

    def _emit(self, level: int, event: str, fields: dict[str, Any]) -> None:
        if not self._logger.isEnabledFor(level):
            return
        record = {
            "ts": round(time.time(), 3),
            "level": logging.getLevelName(level).lower(),
            "logger": self._logger.name,
            "event": event,
            "request_id": request_id_var.get(),
            **_redact(fields),
        }
        self._logger.log(level, json.dumps(record, separators=(",", ":")))

    def debug(self, event: str, **fields: Any) -> None:
        self._emit(logging.DEBUG, event, fields)

    def info(self, event: str, **fields: Any) -> None:
        self._emit(logging.INFO, event, fields)

    def warning(self, event: str, **fields: Any) -> None:
        self._emit(logging.WARNING, event, fields)

    def error(self, event: str, **fields: Any) -> None:
        self._emit(logging.ERROR, event, fields)


def get_logger(name: str) -> StructuredLogger:
    return StructuredLogger(name)


def configure_logging(level: str = "INFO") -> None:
    root = logging.getLogger("jugaad")
    if root.handlers:
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(message)s"))
    root.addHandler(handler)
    root.setLevel(level)
    root.propagate = False
