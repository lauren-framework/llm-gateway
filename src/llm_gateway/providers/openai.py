"""OpenAI provider adapter.

Speaks the OpenAI Chat Completions API: ``Authorization: Bearer`` auth,
``/chat/completions`` (bases conventionally include ``/v1``), function tool
calls, and ``/embeddings``.
"""
from __future__ import annotations

from typing import Any

from llm_gateway.core.registry import Deployment
from llm_gateway.models.canonical import CanonicalRequest, CanonicalResponse
from llm_gateway.protocols.openai import build_chat_payload, parse_chat_response
from llm_gateway.providers.base import ProviderAdapter, UpstreamRequest, join_url

__all__ = ["OpenAIProvider"]


class OpenAIProvider(ProviderAdapter):
    """Adapter for OpenAI-compatible upstreams."""

    name = "openai"
    protocol = "openai"
    supports_embeddings = True
    passthrough_params = frozenset(
        {
            "frequency_penalty",
            "presence_penalty",
            "logprobs",
            "top_logprobs",
            "response_format",
            "seed",
            "user",
            "logit_bias",
            "parallel_tool_calls",
            "service_tier",
            "reasoning_effort",
        }
    )

    def chat_endpoint(self) -> str:
        return "/chat/completions"

    def embeddings_endpoint(self) -> str:
        return "/embeddings"

    def _headers(self, deployment: Deployment, *, auth_token: str | None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {auth_token or 'unused'}"}
        for key, value in deployment.params.headers.items():
            if key.lower() not in ("authorization", "host", "content-length"):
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
        payload = build_chat_payload(request)
        self._apply_params(payload, request, drop_params=drop_params)
        base = deployment.params.api_base or "https://api.openai.com/v1"
        return UpstreamRequest(
            url=join_url(base, self.chat_endpoint()),
            payload=payload,
            headers=self._headers(deployment, auth_token=deployment.params.api_key),
            timeout=timeout,
        )

    def build_embeddings_request(
        self,
        model_alias: str,
        inputs: list[str],
        deployment: Deployment,
        *,
        timeout: float,
    ) -> UpstreamRequest:
        base = deployment.params.api_base or "https://api.openai.com/v1"
        return UpstreamRequest(
            url=join_url(base, self.embeddings_endpoint()),
            payload={"model": deployment.upstream_model, "input": inputs},
            headers=self._headers(deployment, auth_token=deployment.params.api_key),
            timeout=timeout,
        )

    def parse_chat_response(self, payload: dict[str, Any]) -> CanonicalResponse:
        return parse_chat_response(payload)
