"""Global exception handlers: protocol-aware error normalization.

Errors are rendered in the envelope of the API surface the client called:
Anthropic-shaped (``{"type": "error", "error": {...}}``) for ``/v1/messages``,
OpenAI-shaped (``{"error": {...}}``) for the remaining ``/v1`` paths, and
Lauren's default envelope for operational endpoints.
"""
from __future__ import annotations

from lauren import exception_handler
from lauren.exceptions import HTTPError
from lauren.types import Request, Response

from llm_gateway.core.logging import GatewayLogger
from llm_gateway.exceptions import GatewayError, protocol_name_for_path

__all__ = ["GatewayErrorHandler", "FrameworkErrorHandler"]


def _render(error: GatewayError, request: Request) -> Response:
    protocol = protocol_name_for_path(request.path)
    payload = error.payload(protocol)
    return Response.json(payload, status=error.status_code, headers=_headers(error.headers))


def _headers(headers: dict[str, str] | tuple[tuple[str, str], ...]):
    from lauren.types import Headers

    if not headers:
        return None
    items = list(headers.items()) if isinstance(headers, dict) else list(headers)
    return Headers(items) if items else None


@exception_handler(GatewayError)
class GatewayErrorHandler:
    """Renders gateway errors (routing, provider, auth, configuration)."""

    def __init__(self, logger: GatewayLogger) -> None:
        self._logger = logger

    async def catch(self, exc: GatewayError, request: Request) -> Response:
        self._logger.warning(
            "gateway_error",
            code=exc.error_code,
            status=exc.status_code,
            provider=exc.provider,
            path=request.path,
            request_id=request.state.get("gateway.request_id") or "",
            message=exc.message,
        )
        return _render(exc, request)


@exception_handler(HTTPError)
class FrameworkErrorHandler:
    """Re-shapes Lauren's own HTTP errors (401, 404, 413, 422, ...) into the
    client protocol's envelope while preserving status and headers."""

    def __init__(self, logger: GatewayLogger) -> None:
        self._logger = logger

    async def catch(self, exc: HTTPError, request: Request) -> Response:
        self._logger.warning(
            "framework_error",
            code=exc.code,
            status=exc.status_code,
            path=request.path,
            request_id=request.state.get("gateway.request_id") or "",
        )
        if request.path.startswith("/v1"):
            from llm_gateway.exceptions import ANTHROPIC_ERROR_TYPES, OPENAI_ERROR_TYPES

            status = exc.status_code or 500
            message = exc.message or exc.code
            if protocol_name_for_path(request.path) == "anthropic":
                payload = {
                    "type": "error",
                    "error": {"type": ANTHROPIC_ERROR_TYPES.get(status, "api_error"), "message": message},
                }
            else:
                payload = {
                    "error": {
                        "message": message,
                        "type": OPENAI_ERROR_TYPES.get(status, "server_error"),
                        "code": exc.code,
                    }
                }
            return Response.json(payload, status=status, headers=_headers(exc.headers))
        return Response.json(exc.to_payload(), status=exc.status_code or 500, headers=_headers(exc.headers))
