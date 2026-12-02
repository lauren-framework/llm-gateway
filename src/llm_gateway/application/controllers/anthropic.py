"""Anthropic-compatible API surface: ``POST /v1/messages``.

Accepts Anthropic Messages API requests (the exact shape Claude Code sends),
resolves model aliases, dispatches through the gateway, and preserves
Anthropic response semantics for both streaming and non-streaming modes.
Claude Code works unmodified with ``ANTHROPIC_BASE_URL`` pointing here.
"""
from __future__ import annotations

import json

from lauren import Headers, Response, controller, post, use_guards
from lauren.types import Request

from llm_gateway.application.guards.auth import ApiKeyGuard, principal_from_request
from llm_gateway.core.gateway import Gateway, GatewayStream
from llm_gateway.exceptions import AuthorizationError, InvalidRequestError
from llm_gateway.protocols.anthropic import ANTHROPIC_VERSION, parse_chat_request

__all__ = ["AnthropicController"]

_SSE_HEADERS = (
    ("cache-control", "no-cache"),
    ("connection", "keep-alive"),
    ("x-accel-buffering", "no"),
)


async def _decode_body(request: Request) -> dict:
    """Read and JSON-decode the request body."""
    try:
        body = json.loads((await request.body()) or b"{}")
    except ValueError as exc:
        raise InvalidRequestError(f"request body is not valid JSON: {exc}") from exc
    if not isinstance(body, dict):
        raise InvalidRequestError("request body must be a JSON object")
    return body


@controller("/v1", tags=["anthropic"])
@use_guards(ApiKeyGuard)
class AnthropicController:
    """Anthropic Messages API endpoints."""

    def __init__(self, gateway: Gateway) -> None:
        self._gateway = gateway

    @post("/messages", on_disconnect="cancel")
    async def messages(self, request: Request) -> Response:
        """Handle ``POST /v1/messages`` (streaming and non-streaming)."""
        payload = await _decode_body(request)
        alias, canonical = parse_chat_request(payload)
        self._enforce_model_access(request, alias)
        result = await self._gateway.dispatch(canonical, alias, client_protocol="anthropic")
        if isinstance(result, GatewayStream):
            headers = Headers([*_SSE_HEADERS, *sorted(result.headers.items())])
            return Response.stream(result.iterator, media_type="text/event-stream", headers=headers)
        upstream_headers = Headers(sorted(result.headers.items()))
        return Response.json(result.payload, status=200, headers=upstream_headers)

    @post("/messages/count_tokens", on_disconnect="cancel")
    async def count_tokens(self, request: Request) -> Response:
        """Handle ``POST /v1/messages/count_tokens``."""
        payload = await _decode_body(request)
        alias, canonical = parse_chat_request(payload)
        self._enforce_model_access(request, alias)
        tokens = await self._gateway.count_tokens(canonical, alias)
        return Response.json({"input_tokens": tokens})

    @staticmethod
    def _enforce_model_access(request: Request, alias: str) -> None:
        principal = principal_from_request(request)
        if principal is not None and not principal.can_access_model(alias):
            raise AuthorizationError(f"API key '{principal.name}' may not access model '{alias}'")

    @staticmethod
    def anthropic_version() -> str:
        """The Anthropic API version the gateway advertises."""
        return ANTHROPIC_VERSION
