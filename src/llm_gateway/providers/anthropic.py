"""Anthropic provider adapter.

Speaks the Anthropic Messages API: ``/v1/messages`` with ``x-api-key`` and
``anthropic-version`` authentication, system prompts, tool use, thinking
configuration, streaming events, and ``/v1/messages/count_tokens``.
"""
from __future__ import annotations

from typing import Any

from llm_gateway.core.registry import Deployment
from llm_gateway.models.canonical import CanonicalRequest, CanonicalResponse
from llm_gateway.protocols.anthropic import (
    ANTHROPIC_VERSION,
    build_upstream_payload,
    parse_chat_request,
)
from llm_gateway.providers.base import ProviderAdapter, UpstreamRequest, join_url

__all__ = ["AnthropicProvider"]


class AnthropicProvider(ProviderAdapter):
    """Adapter for Anthropic-compatible upstreams."""

    name = "anthropic"
    protocol = "anthropic"
    supports_count_tokens = True
    passthrough_params = frozenset({"metadata"})

    def chat_endpoint(self) -> str:
        return "/v1/messages"

    def count_tokens_endpoint(self) -> str:
        return "/v1/messages/count_tokens"

    def _headers(self, deployment: Deployment, *, auth_token: str | None) -> dict[str, str]:
        headers = {
            "x-api-key": auth_token or "unused",
            "anthropic-version": deployment.params.headers.get("anthropic-version", ANTHROPIC_VERSION),
        }
        for key, value in deployment.params.headers.items():
            if key.lower() not in ("authorization", "x-api-key", "host", "content-length"):
                headers[key] = value
        return headers

    def build_chat_request(
        self,
        request: CanonicalRequest,
        deployment: Deployment,
        *,
        timeout: float,
        drop_params: bool,
    ) -> UpstreamRequest:
        payload = build_upstream_payload(request)
        self._apply_params(payload, request, drop_params=drop_params)
        base = deployment.params.api_base or "https://api.anthropic.com"
        return UpstreamRequest(
            url=join_url(base, self.chat_endpoint()),
            payload=payload,
            headers=self._headers(deployment, auth_token=deployment.params.api_key),
            timeout=timeout,
        )

    def build_count_tokens_request(
        self,
        request: CanonicalRequest,
        deployment: Deployment,
        *,
        timeout: float,
    ) -> UpstreamRequest:
        payload = build_upstream_payload(request)
        payload.pop("stream", None)
        payload.pop("stream_options", None)
        base = deployment.params.api_base or "https://api.anthropic.com"
        return UpstreamRequest(
            url=join_url(base, self.count_tokens_endpoint()),
            payload=payload,
            headers=self._headers(deployment, auth_token=deployment.params.api_key),
            timeout=timeout,
        )

    def parse_chat_response(self, payload: dict[str, Any]) -> CanonicalResponse:
        from llm_gateway.models.canonical import (
            CanonicalUsage,
            ImageBlock,
            StopReason,
            TextBlock,
            ToolCallBlock,
        )

        content = payload.get("content") or []
        blocks: list[Any] = []
        for block in content:
            block_type = block.get("type")
            if block_type == "text":
                blocks.append(TextBlock(str(block.get("text", ""))))
            elif block_type == "tool_use":
                blocks.append(
                    ToolCallBlock(
                        id=str(block.get("id", "")),
                        name=str(block.get("name", "")),
                        arguments=block.get("input") or {},
                    )
                )
            elif block_type == "image":
                source = block.get("source") or {}
                blocks.append(
                    ImageBlock(media_type=str(source.get("media_type", "")), data=str(source.get("data", "")))
                )
        usage_raw = payload.get("usage") or {}
        usage = CanonicalUsage(
            input_tokens=int(usage_raw.get("input_tokens") or 0),
            output_tokens=int(usage_raw.get("output_tokens") or 0),
            cache_read_tokens=int(usage_raw.get("cache_read_input_tokens") or 0),
            cache_creation_tokens=int(usage_raw.get("cache_creation_input_tokens") or 0),
        )
        return CanonicalResponse(
            id=str(payload.get("id", "")),
            model=str(payload.get("model", "")),
            content=tuple(blocks),
            stop_reason=StopReason.parse(payload.get("stop_reason")),
            usage=usage,
        )

    @staticmethod
    def parse_client_request(payload: dict[str, Any]) -> tuple[str, CanonicalRequest]:
        """Parse a client Anthropic request (delegates to the protocol module)."""
        return parse_chat_request(payload)
