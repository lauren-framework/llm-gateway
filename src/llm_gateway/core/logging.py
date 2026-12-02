"""Structured logging for gateway components.

Gateway services log JSON lines (one event per line) with stable field names
and no sensitive content: prompts, completions and credentials are never
logged. Request identifiers are attached by middleware through request state.
"""
from __future__ import annotations

import json
import logging
import sys
import time
from typing import Any

__all__ = ["GatewayLogger"]

_GATEWAY_LOGGER_NAME = "llm_gateway"


class GatewayLogger:
    """Emits structured JSON log lines for gateway events."""

    def __init__(self, *, name: str = _GATEWAY_LOGGER_NAME, stream: Any = None, enabled: bool = True) -> None:
        self._enabled = enabled
        self._logger = logging.getLogger(name)
        if not self._logger.handlers:
            handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
            handler.setFormatter(logging.Formatter("%(message)s"))
            self._logger.addHandler(handler)
            self._logger.setLevel(logging.INFO)
            self._logger.propagate = False

    def _emit(self, level: str, event: str, fields: dict[str, Any]) -> None:
        if not self._enabled:
            return
        payload = {"ts": round(time.time(), 3), "level": level, "event": event}
        payload.update(fields)
        line = json.dumps(payload, separators=(",", ":"), default=str)
        if level == "error":
            self._logger.error(line)
        elif level == "warning":
            self._logger.warning(line)
        elif level == "debug":
            self._logger.debug(line)
        else:
            self._logger.info(line)

    def info(self, event: str, **fields: Any) -> None:
        """Log an informational event."""
        self._emit("info", event, fields)

    def warning(self, event: str, **fields: Any) -> None:
        """Log a warning event."""
        self._emit("warning", event, fields)

    def error(self, event: str, **fields: Any) -> None:
        """Log an error event."""
        self._emit("error", event, fields)

    def debug(self, event: str, **fields: Any) -> None:
        """Log a debug event."""
        self._emit("debug", event, fields)


def default_gateway_logger() -> GatewayLogger:
    """A logger writing JSON lines to stderr."""
    return GatewayLogger(stream=sys.stderr)
