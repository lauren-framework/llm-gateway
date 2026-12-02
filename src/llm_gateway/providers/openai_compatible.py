"""OpenAI-compatible provider adapter.

For third-party servers exposing an OpenAI-compatible surface (vLLM, Ollama,
LiteLLM itself, ...). Configurable base URL, API key, model identifier,
custom headers, timeout and TLS verification all come from the deployment's
``litellm_params``; behaviour matches :class:`OpenAIProvider` with the base
URL treated as required rather than defaulted.
"""
from __future__ import annotations

from llm_gateway.exceptions import ConfigurationError
from llm_gateway.models.canonical import CanonicalRequest
from llm_gateway.providers.base import UpstreamRequest
from llm_gateway.providers.openai import OpenAIProvider

__all__ = ["OpenAICompatibleProvider"]


class OpenAICompatibleProvider(OpenAIProvider):
    """Adapter for OpenAI-compatible third-party upstreams."""

    name = "openai_compatible"
    protocol = "openai"

    def build_chat_request(
        self,
        request: CanonicalRequest,
        deployment,
        *,
        timeout: float,
        drop_params: bool,
    ) -> UpstreamRequest:
        if not deployment.params.api_base:
            raise ConfigurationError(
                f"deployment '{deployment.alias}' requires api_base for provider '{self.name}'"
            )
        return super().build_chat_request(request, deployment, timeout=timeout, drop_params=drop_params)
