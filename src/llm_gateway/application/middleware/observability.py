"""Global Lauren middleware for observability and safety."""
from __future__ import annotations

import time
import uuid

from lauren import Scope, injectable, middleware
from lauren.types import Request, Response

from llm_gateway.core.logging import GatewayLogger

__all__ = ["RequestContextMiddleware", "AccessLogMiddleware", "REQUEST_START", "REQUEST_ID"]

REQUEST_START = "gateway.request_start"
REQUEST_ID = "gateway.request_id"


@middleware()
@injectable(scope=Scope.SINGLETON)
class RequestContextMiddleware:
    """Assigns a request id and records the request start time.

    The id is taken from the inbound ``x-request-id`` header when present
    (helpful for tracing through proxies) and generated otherwise. The
    response always carries ``x-request-id``.
    """

    async def dispatch(self, request: Request, call_next) -> Response:
        incoming = request.headers.get("x-request-id", "").strip()
        request_id = incoming or uuid.uuid4().hex
        request.state.set(REQUEST_ID, request_id)
        request.state.set(REQUEST_START, time.monotonic())
        response = await call_next(request)
        return response.with_header("x-request-id", request_id)


@middleware()
@injectable(scope=Scope.SINGLETON)
class AccessLogMiddleware:
    """Structured access logging — one JSON line per completed request.

    Logged fields: method, path, status, duration, request id and stream flag.
    Query strings, headers, bodies and credentials are never logged.
    """

    def __init__(self, logger: GatewayLogger) -> None:
        self._logger = logger

    async def dispatch(self, request: Request, call_next) -> Response:
        started = time.monotonic()
        response = await call_next(request)
        duration_ms = (time.monotonic() - started) * 1000.0
        self._logger.info(
            "access",
            method=request.method,
            path=request.path,
            status=response.status_code,
            duration_ms=round(duration_ms, 2),
            request_id=request.state.get(REQUEST_ID) or "",
            streamed=response.media_type == "text/event-stream",
        )
        return response
