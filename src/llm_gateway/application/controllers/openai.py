"""OpenAI-compatible API surface.

Implements ``POST /v1/chat/completions``, ``POST /v1/completions``,
``POST /v1/embeddings`` and ``GET /v1/models`` with OpenAI-compatible request
and response structures and Server-Sent Events streaming.
"""
from __future__ import annotations

import json

from lauren import Headers, Response, controller, get, post, use_guards
from lauren.types import Request

from llm_gateway.application.guards.auth import ApiKeyGuard, principal_from_request
from llm_gateway.core.gateway import Gateway, GatewayStream
from llm_gateway.exceptions import AuthorizationError, InvalidRequestError
from llm_gateway.protocols.openai import (
    parse_chat_request,
    parse_completions_request,
    parse_embeddings_request,
)

__all__ = ["OpenAIController"]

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


@controller("/v1", tags=["openai"])
@use_guards(ApiKeyGuard)
class OpenAIController:
    """OpenAI Chat Completions API endpoints."""

    def __init__(self, gateway: Gateway) -> None:
        self._gateway = gateway

    @post("/chat/completions", on_disconnect="cancel")
    async def chat_completions(self, request: Request) -> Response:
        """Handle ``POST /v1/chat/completions`` (streaming and non-streaming)."""
        payload = await _decode_body(request)
        alias, canonical = parse_chat_request(payload)
        self._enforce_model_access(request, alias)
        result = await self._gateway.dispatch(canonical, alias, client_protocol="openai")
        if isinstance(result, GatewayStream):
            headers = Headers([*_SSE_HEADERS, *sorted(result.headers.items())])
            return Response.stream(result.iterator, media_type="text/event-stream", headers=headers)
        return Response.json(result.payload, headers=Headers(sorted(result.headers.items())))

    @post("/completions", on_disconnect="cancel")
    async def completions(self, request: Request) -> Response:
        """Handle ``POST /v1/completions`` (legacy text completion)."""
        payload = await _decode_body(request)
        alias, canonical = parse_completions_request(payload)
        self._enforce_model_access(request, alias)
        result = await self._gateway.dispatch(
            canonical, alias, client_protocol="openai", response_shape="completions"
        )
        if isinstance(result, GatewayStream):
            headers = Headers([*_SSE_HEADERS, *sorted(result.headers.items())])
            return Response.stream(result.iterator, media_type="text/event-stream", headers=headers)
        return Response.json(result.payload)

    @post("/embeddings", on_disconnect="cancel")
    async def embeddings(self, request: Request) -> Response:
        """Handle ``POST /v1/embeddings`` (OpenAI-family providers only)."""
        payload = await _decode_body(request)
        alias, inputs = parse_embeddings_request(payload)
        self._enforce_model_access(request, alias)
        result = await self._gateway.embeddings(alias, inputs)
        return Response.json(result)

    @get("/models")
    async def models(self, request: Request) -> Response:
        """Handle ``GET /v1/models`` — the gateway's model catalog."""
        principal = principal_from_request(request)
        allowed = principal.allowed_models if principal is not None else None
        catalog = self._gateway.models_catalog(allowed)
        return Response.json({"object": "list", "data": catalog})

    @staticmethod
    def _enforce_model_access(request: Request, alias: str) -> None:
        principal = principal_from_request(request)
        if principal is not None and not principal.can_access_model(alias):
            raise AuthorizationError(f"API key '{principal.name}' may not access model '{alias}'")
