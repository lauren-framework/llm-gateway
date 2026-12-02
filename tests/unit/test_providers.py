"""Unit tests: provider adapters and the provider manager."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from llm_gateway.core.configuration import Bootstrap, ConfigurationManager
from llm_gateway.core.registry import Deployment, ModelRegistry
from llm_gateway.exceptions import (
    ConfigurationError,
    ProviderError,
    UnsupportedParameterError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)
from llm_gateway.models.canonical import CanonicalMessage, CanonicalParams, CanonicalRequest, Role, TextBlock
from llm_gateway.providers.anthropic import AnthropicProvider
from llm_gateway.providers.base import UpstreamRequest, join_url
from llm_gateway.providers.manager import ProviderManager
from llm_gateway.providers.openai import OpenAIProvider
from llm_gateway.providers.openai_compatible import OpenAICompatibleProvider


def canonical_request(**overrides) -> CanonicalRequest:
    params = overrides.pop("params", None) or CanonicalParams(max_tokens=100)
    return CanonicalRequest(
        model=overrides.pop("model", "alias"),
        messages=(CanonicalMessage(role=Role.USER, content=(TextBlock("hi"),)),),
        params=params,
        **overrides,
    )


def deployment(**overrides) -> Deployment:
    from llm_gateway.core.configuration import LiteLLMParams

    params = LiteLLMParams(
        model=overrides.pop("model", "anthropic/alias"),
        api_base=overrides.pop("api_base", "http://upstream"),
        api_key=overrides.pop("api_key", "k1"),
        **overrides.pop("extra", {}),
    )
    return Deployment(
        id="d1",
        alias="alias",
        upstream_model=params.upstream_model,
        provider_type=params.provider_type,
        params=params,
    )


class TestJoinUrl:
    def test_anthropic_style(self) -> None:
        assert join_url("http://h:8000", "/v1/messages") == "http://h:8000/v1/messages"

    def test_openai_style_base_includes_v1(self) -> None:
        assert join_url("http://h:8000/v1", "/chat/completions") == "http://h:8000/v1/chat/completions"

    def test_no_duplicate_v1(self) -> None:
        assert join_url("http://h:8000/v1", "/v1/messages") == "http://h:8000/v1/messages"

    def test_trailing_slash_normalized(self) -> None:
        assert join_url("http://h:8000/", "/v1/messages") == "http://h:8000/v1/messages"


class TestAnthropicAdapter:
    def test_build_request(self) -> None:
        adapter = AnthropicProvider()
        upreq = adapter.build_chat_request(
            canonical_request(),
            deployment(api_key="os.environ/NOPE" if False else "key-value"),
            timeout=30,
            drop_params=True,
        )
        assert upreq.url == "http://upstream/v1/messages"
        assert upreq.headers["x-api-key"] == "key-value"
        assert upreq.headers["anthropic-version"] == "2023-06-01"
        assert upreq.payload["model"] == "alias"
        assert upreq.timeout == 30

    def test_custom_headers_and_version(self) -> None:
        dep = deployment(extra={"headers": {"anthropic-version": "2024-01-01", "x-custom": "1"}})
        adapter = AnthropicProvider()
        upreq = adapter.build_chat_request(canonical_request(), dep, timeout=30, drop_params=True)
        assert upreq.headers["anthropic-version"] == "2024-01-01"
        assert upreq.headers["x-custom"] == "1"

    def test_metadata_passthrough(self) -> None:
        adapter = AnthropicProvider()
        params = CanonicalParams(max_tokens=10, metadata={"u": 1})
        upreq = adapter.build_chat_request(canonical_request(params=params), deployment(), timeout=1, drop_params=True)
        assert upreq.payload["metadata"] == {"u": 1}

    def test_unsupported_param_drop_mode(self) -> None:
        adapter = AnthropicProvider()
        params = CanonicalParams(max_tokens=10, extra={"frequency_penalty": 0.5})
        upreq = adapter.build_chat_request(canonical_request(params=params), deployment(), timeout=1, drop_params=True)
        assert "frequency_penalty" not in upreq.payload

    def test_unsupported_param_strict_mode(self) -> None:
        adapter = AnthropicProvider()
        params = CanonicalParams(max_tokens=10, extra={"frequency_penalty": 0.5})
        with pytest.raises(UnsupportedParameterError):
            adapter.build_chat_request(canonical_request(params=params), deployment(), timeout=1, drop_params=False)

    def test_count_tokens_request(self) -> None:
        adapter = AnthropicProvider()
        upreq = adapter.build_count_tokens_request(canonical_request(), deployment(), timeout=5)
        assert upreq.url == "http://upstream/v1/messages/count_tokens"
        assert "stream" not in upreq.payload

    def test_parse_response_with_tool_use(self) -> None:
        adapter = AnthropicProvider()
        payload = {
            "id": "msg_1",
            "model": "up",
            "content": [
                {"type": "text", "text": "Let me"},
                {"type": "tool_use", "id": "t1", "name": "f", "input": {"a": 1}},
            ],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 2, "output_tokens": 3, "cache_read_input_tokens": 4},
        }
        response = adapter.parse_chat_response(payload)
        assert response.stop_reason.value == "tool_use"
        assert response.usage.cache_read_tokens == 4
        assert response.content[1].arguments == {"a": 1}

    def test_normalize_error_with_retry_after(self) -> None:
        adapter = AnthropicProvider()
        error = adapter.normalize_error(
            429,
            {"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}},
            httpx.Headers({"retry-after": "12"}),
        )
        assert error.status_code == 429
        assert error.headers == {"Retry-After": "12"}
        assert error.retryable is True


class TestOpenAIAdapter:
    def test_build_request(self) -> None:
        adapter = OpenAIProvider()
        upreq = adapter.build_chat_request(canonical_request(), deployment(model="openai/alias", api_key="k2"), timeout=15, drop_params=True)
        assert upreq.url == "http://upstream/chat/completions"
        assert upreq.headers["Authorization"] == "Bearer k2"

    def test_default_base_url(self) -> None:
        adapter = OpenAIProvider()
        dep = deployment(model="openai/alias", api_base=None)
        upreq = adapter.build_chat_request(canonical_request(), dep, timeout=5, drop_params=True)
        assert upreq.url == "https://api.openai.com/v1/chat/completions"

    def test_embeddings_request(self) -> None:
        adapter = OpenAIProvider()
        upreq = adapter.build_embeddings_request("alias", ["a", "b"], deployment(), timeout=9)
        assert upreq.url == "http://upstream/embeddings"
        assert upreq.payload == {"model": "alias", "input": ["a", "b"]}
        assert adapter.supports_embeddings is True
        assert not AnthropicProvider().supports_embeddings

    def test_normalize_error_shapes(self) -> None:
        adapter = OpenAIProvider()
        error = adapter.normalize_error(400, {"error": {"message": "bad", "type": "invalid_request_error", "code": "bad"}})
        assert error.status_code == 400
        assert error.retryable is False
        assert error.upstream_code == "bad"

    def test_normalize_error_string_body(self) -> None:
        adapter = OpenAIProvider()
        error = adapter.normalize_error(502, "gateway exploded")
        assert "gateway exploded" in error.message

    def test_normalize_error_empty_body(self) -> None:
        adapter = OpenAIProvider()
        error = adapter.normalize_error(500, None)
        assert error.status_code == 500


class TestOpenAICompatibleAdapter:
    def test_requires_api_base(self) -> None:
        adapter = OpenAICompatibleProvider()
        dep = deployment(model="openai/alias", api_base=None)
        with pytest.raises(ConfigurationError, match="api_base"):
            adapter.build_chat_request(canonical_request(), dep, timeout=1, drop_params=True)

    def test_with_api_base_delegates(self) -> None:
        adapter = OpenAICompatibleProvider()
        upreq = adapter.build_chat_request(canonical_request(), deployment(), timeout=1, drop_params=True)
        assert upreq.url == "http://upstream/chat/completions"


class TestProviderManager:
    def make_manager(self) -> ProviderManager:
        config = """
model_list:
  - model_name: m
    litellm_params:
      model: anthropic/m
      api_base: http://upstream
litellm_settings:
  request_timeout: 25
"""
        manager = ConfigurationManager(Bootstrap(config_text=config))
        return ProviderManager(manager, Bootstrap(config_text=config))

    def test_adapter_registry(self) -> None:
        manager = self.make_manager()
        assert isinstance(manager.adapter_for("anthropic"), AnthropicProvider)
        assert isinstance(manager.adapter_for("openai"), OpenAIProvider)
        assert isinstance(manager.adapter_for("openai_compatible"), OpenAICompatibleProvider)
        with pytest.raises(ConfigurationError):
            manager.adapter_for("cohere")

    def test_build_request_chat(self) -> None:
        manager = self.make_manager()
        manager._config_manager.config.model_list[0]
        from llm_gateway.core.registry import ModelRegistry

        registry = ModelRegistry(manager._config_manager)
        dep = registry.deployments_for("m")[0]
        adapter, upreq = manager.build_request(dep, canonical_request(model="m"))
        assert isinstance(adapter, AnthropicProvider)
        assert upreq.timeout == 25

    def test_build_request_count_tokens(self) -> None:
        manager = self.make_manager()
        registry = ModelRegistry(manager._config_manager)
        dep = registry.deployments_for("m")[0]
        _adapter, upreq = manager.build_request(dep, canonical_request(model="m"), kind="count_tokens")
        assert "count_tokens" in upreq.url

    def test_execute_success(self) -> None:
        manager = self.make_manager()
        registry = ModelRegistry(manager._config_manager)
        dep = registry.deployments_for("m")[0]
        adapter, upreq = manager.build_request(dep, canonical_request(model="m"))
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, json={"id": "x", "content": [], "usage": {}})
        )
        manager._bootstrap.transport_factory = lambda d: transport
        manager._clients.clear()
        import asyncio

        payload = asyncio.run(manager.execute(dep, adapter, upreq))
        assert payload["id"] == "x"

    def test_execute_timeout_normalized(self) -> None:
        manager = self.make_manager()
        registry = ModelRegistry(manager._config_manager)
        dep = registry.deployments_for("m")[0]

        def handler(request):
            raise httpx.ReadTimeout("timed out")

        transport = httpx.MockTransport(handler)
        manager._bootstrap.transport_factory = lambda d: transport
        manager._clients.clear()
        adapter, upreq = manager.build_request(dep, canonical_request(model="m"))
        with pytest.raises(UpstreamTimeoutError):
            import asyncio

            asyncio.run(manager.execute(dep, adapter, upreq))

    def test_execute_connect_error_normalized(self) -> None:
        manager = self.make_manager()
        registry = ModelRegistry(manager._config_manager)
        dep = registry.deployments_for("m")[0]

        def handler(request):
            raise httpx.ConnectError("refused")

        transport = httpx.MockTransport(handler)
        manager._bootstrap.transport_factory = lambda d: transport
        manager._clients.clear()
        adapter, upreq = manager.build_request(dep, canonical_request(model="m"))
        with pytest.raises(UpstreamUnavailableError):
            import asyncio

            asyncio.run(manager.execute(dep, adapter, upreq))

    def test_execute_provider_error(self) -> None:
        manager = self.make_manager()
        registry = ModelRegistry(manager._config_manager)
        dep = registry.deployments_for("m")[0]
        transport = httpx.MockTransport(
            lambda request: httpx.Response(429, json={"error": {"message": "rate limited"}}, headers={"retry-after": "3"})
        )
        manager._bootstrap.transport_factory = lambda d: transport
        manager._clients.clear()
        adapter, upreq = manager.build_request(dep, canonical_request(model="m"))
        with pytest.raises(ProviderError) as exc_info:
            import asyncio

            asyncio.run(manager.execute(dep, adapter, upreq))
        assert exc_info.value.status_code == 429
        assert exc_info.value.headers == {"Retry-After": "3"}

    def test_execute_undecodable_body(self) -> None:
        manager = self.make_manager()
        registry = ModelRegistry(manager._config_manager)
        dep = registry.deployments_for("m")[0]
        transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"not-json"))
        manager._bootstrap.transport_factory = lambda d: transport
        manager._clients.clear()
        adapter, upreq = manager.build_request(dep, canonical_request(model="m"))
        with pytest.raises(ProviderError, match="undecodable"):
            import asyncio

            asyncio.run(manager.execute(dep, adapter, upreq))

    def test_open_stream_non_2xx(self) -> None:
        manager = self.make_manager()
        registry = ModelRegistry(manager._config_manager)
        dep = registry.deployments_for("m")[0]
        transport = httpx.MockTransport(lambda request: httpx.Response(500, json={"error": {"message": "boom"}}))
        manager._bootstrap.transport_factory = lambda d: transport
        manager._clients.clear()
        adapter, upreq = manager.build_request(dep, canonical_request(model="m"))
        with pytest.raises(ProviderError):
            import asyncio

            asyncio.run(manager.open_stream(dep, adapter, upreq))

    def test_aclose_clients(self) -> None:
        manager = self.make_manager()
        registry = ModelRegistry(manager._config_manager)
        dep = registry.deployments_for("m")[0]
        manager._client_for(dep)  # force client creation

        async def run():
            await manager.aclose()

        asyncio.run(run())
        assert manager._clients == {}

    def test_upstream_request_defaults(self) -> None:
        upreq = UpstreamRequest(url="http://x", payload={})
        assert upreq.headers == {}
        assert upreq.timeout == 600.0
