"""Provider adapter abstraction.

A provider adapter owns everything specific to one upstream API family:

* request transformation (canonical -> upstream payload),
* authentication headers,
* endpoint construction,
* response transformation (upstream payload -> canonical),
* streaming frame parsing,
* error normalization,
* parameter support boundaries (``drop_params`` semantics).

Adapters are pure: they never perform I/O and never depend on the web
framework. HTTP communication lives in
:class:`llm_gateway.providers.manager.ProviderManager`.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import httpx

from llm_gateway.core.registry import Deployment
from llm_gateway.exceptions import ConfigurationError, ProviderError
from llm_gateway.models.canonical import CanonicalRequest, CanonicalResponse

__all__ = ["ProviderAdapter", "UpstreamRequest"]


@dataclass(frozen=True)
class UpstreamRequest:
    """Everything needed to perform one upstream HTTP call.

    Attributes:
        url: Absolute URL of the upstream endpoint.
        payload: JSON body to send.
        headers: Headers including authentication.
        timeout: Effective timeout in seconds.
        json_body: Whether ``payload`` is sent as JSON (always true today).
    """

    url: str
    payload: dict[str, Any]
    headers: dict[str, str] = field(default_factory=dict)
    timeout: float = 600.0


def join_url(base: str, path: str) -> str:
    """Join an API base URL and an endpoint path without duplicating ``/v1``.

    Anthropic bases look like ``https://api.anthropic.com`` while OpenAI
    bases conventionally include ``/v1``. When a base already ends with the
    first segment of the path, the duplicate segment is collapsed.
    """
    base = base.rstrip("/")
    path = "/" + path.lstrip("/")
    segments = path.split("/", 2)
    first = f"/{segments[1]}" if len(segments) > 1 else ""
    if first and first != "/" and base.endswith(first):
        path = path[len(first):]
        if not path:
            path = "/"
    return base + path


class ProviderAdapter(ABC):
    """Base class for provider adapters.

    Class attributes:
        name: Provider type identifier (``anthropic``, ``openai``,
            ``openai_compatible``).
        protocol: Wire protocol spoken by the upstream (``anthropic`` or
            ``openai``); used by the streaming relay.
        supports_embeddings: Whether the upstream serves ``/v1/embeddings``.
        supports_count_tokens: Whether the upstream serves Anthropic-style
            token counting.
        passthrough_params: Extra canonical params the upstream accepts.
    """

    name: str = "base"
    protocol: str = "openai"
    supports_embeddings: bool = False
    supports_count_tokens: bool = False
    passthrough_params: frozenset[str] = frozenset()

    # --- endpoints -------------------------------------------------------------

    @abstractmethod
    def chat_endpoint(self) -> str:
        """Upstream path for chat-style completion calls."""

    def embeddings_endpoint(self) -> str:
        """Upstream path for embedding calls."""
        raise ConfigurationError(f"provider '{self.name}' does not support embeddings")

    def count_tokens_endpoint(self) -> str:
        """Upstream path for token counting."""
        raise ConfigurationError(f"provider '{self.name}' does not support token counting")

    # --- requests -----------------------------------------------------------------

    @abstractmethod
    def build_chat_request(
        self,
        request: CanonicalRequest,
        deployment: Deployment,
        *,
        timeout: float,
        drop_params: bool,
    ) -> UpstreamRequest:
        """Transform a canonical chat request into an upstream HTTP request.

        Raises:
            UnsupportedParameterError: When a parameter is unsupported and
                ``drop_params`` is ``False``.
        """

    def build_embeddings_request(
        self,
        model_alias: str,
        inputs: list[str],
        deployment: Deployment,
        *,
        timeout: float,
    ) -> UpstreamRequest:
        """Transform an embeddings request (OpenAI-family providers only)."""
        raise ConfigurationError(f"provider '{self.name}' does not support embeddings")

    def build_count_tokens_request(
        self,
        request: CanonicalRequest,
        deployment: Deployment,
        *,
        timeout: float,
    ) -> UpstreamRequest:
        """Transform a token-count request (Anthropic-family providers only)."""
        raise ConfigurationError(f"provider '{self.name}' does not support token counting")

    def _apply_params(self, payload: dict[str, Any], request: CanonicalRequest, *, drop_params: bool) -> None:
        """Apply supported extra parameters from ``request.params.extra``.

        Raises:
            UnsupportedParameterError: When an unsupported parameter is found
                and ``drop_params`` is ``False``.
        """
        from llm_gateway.exceptions import UnsupportedParameterError

        unsupported = sorted(set(request.params.extra) - set(self.passthrough_params))
        if unsupported and not drop_params:
            raise UnsupportedParameterError(
                f"provider '{self.name}' does not support parameters: {', '.join(unsupported)}"
            )
        for key in self.passthrough_params & set(request.params.extra):
            payload[key] = request.params.extra[key]

    # --- responses ---------------------------------------------------------------

    @abstractmethod
    def parse_chat_response(self, payload: dict[str, Any]) -> CanonicalResponse:
        """Normalize an upstream non-streaming chat response."""

    # --- errors ------------------------------------------------------------------

    def normalize_error(
        self,
        status: int,
        payload: Any,
        headers: httpx.Headers | None = None,
        *,
        provider: str | None = None,
    ) -> ProviderError:
        """Normalize an upstream error response into :class:`ProviderError`.

        Args:
            status: Upstream HTTP status.
            payload: Decoded upstream JSON body (or ``None``).
            headers: Upstream response headers (``retry-after`` is honored).
            provider: Provider name for attribution.
        """
        message, code = self._extract_error(payload, status)
        extra_headers: dict[str, str] = {}
        if headers is not None:
            retry_after = headers.get("retry-after")
            if retry_after:
                extra_headers["Retry-After"] = retry_after
        return ProviderError(
            message,
            upstream_status=status,
            upstream_code=code,
            provider=provider or self.name,
            headers=extra_headers or None,
        )

    def _extract_error(self, payload: Any, status: int) -> tuple[str, str | None]:
        """Extract ``(message, code)`` from an upstream error body."""
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                message = str(error.get("message") or error.get("type") or f"provider error {status}")
                code = error.get("code") or error.get("type")
                return message, str(code) if code else None
            if isinstance(error, str):
                return error, None
            for key in ("message", "error", "detail", "msg"):
                if key in payload:
                    value = payload[key]
                    return str(value), None
            if payload.get("type") == "error" and isinstance(payload.get("error"), dict):
                inner = payload["error"]
                return str(inner.get("message", f"provider error {status}")), str(inner.get("type") or "")
        if isinstance(payload, str) and payload:
            return payload[:500], None
        return f"provider error {status}", None
