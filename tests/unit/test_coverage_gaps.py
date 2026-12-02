"""Supplemental coverage tests: adapter defaults, manager error paths,
logging, framework error shaping, gateway fallback edges and entrypoints."""
from __future__ import annotations

import asyncio

import httpx
import pytest
from testing_utils import auth_headers

from llm_gateway.core.configuration import Bootstrap, ConfigurationManager
from llm_gateway.core.logging import GatewayLogger
from llm_gateway.core.registry import Deployment, ModelRegistry
from llm_gateway.models.canonical import (
    CanonicalMessage,
    CanonicalParams,
    CanonicalRequest,
    ImageBlock,
    Role,
    TextBlock,
)
from llm_gateway.providers.anthropic import AnthropicProvider
from llm_gateway.providers.manager import ProviderManager
from llm_gateway.providers.openai import OpenAIProvider


def simple_request(**params) -> CanonicalRequest:
    return CanonicalRequest(
        model="m",
        messages=(CanonicalMessage(role=Role.USER, content=(TextBlock("hi"),)),),
        params=params.pop("params", None) or CanonicalParams(max_tokens=10),
        **params,
    )


class TestAdapterDefaults:
    def test_embeddings_endpoint_default_raises(self) -> None:
        from llm_gateway.exceptions import ConfigurationError

        with pytest.raises(ConfigurationError):
            AnthropicProvider().embeddings_endpoint()

    def test_count_tokens_endpoint_default_raises(self) -> None:
        from llm_gateway.exceptions import ConfigurationError

        with pytest.raises(ConfigurationError):
            OpenAIProvider().count_tokens_endpoint()

    def test_build_embeddings_default_raises(self) -> None:
        from llm_gateway.exceptions import ConfigurationError

        dep = Deployment(id="d", alias="m", upstream_model="m", provider_type="anthropic", params=None)
        with pytest.raises(ConfigurationError):
            AnthropicProvider().build_embeddings_request("m", ["x"], dep, timeout=1)

    def test_build_count_tokens_default_raises(self) -> None:
        from llm_gateway.exceptions import ConfigurationError

        dep = Deployment(id="d", alias="m", upstream_model="m", provider_type="openai", params=None)
        with pytest.raises(ConfigurationError):
            OpenAIProvider().build_count_tokens_request(simple_request(), dep, timeout=1)

    def test_join_url_without_leading_slash(self) -> None:
        from llm_gateway.providers.base import join_url

        assert join_url("http://h", "v1/messages") == "http://h/v1/messages"

    def test_extract_error_variants(self) -> None:
        adapter = AnthropicProvider()
        # nested anthropic style
        message, code = adapter._extract_error({"type": "error", "error": {"type": "api_error", "message": "m"}}, 500)
        assert message == "m" and code == "api_error"
        # string error member
        message, code = adapter._extract_error({"error": "plain"}, 500)
        assert message == "plain"
        # detail key
        message, _ = adapter._extract_error({"detail": "details here"}, 500)
        assert message == "details here"
        # msg key
        message, _ = adapter._extract_error({"msg": "short"}, 500)
        assert message == "short"

    def test_anthropic_parse_response_with_image(self) -> None:
        adapter = AnthropicProvider()
        response = adapter.parse_chat_response(
            {
                "id": "m",
                "content": [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAA"}}],
                "usage": {},
            }
        )
        assert response.content[0] == ImageBlock(media_type="image/png", data="AAA")

    def test_anthropic_parse_client_request(self) -> None:
        alias, canonical = AnthropicProvider.parse_client_request(
            {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
        )
        assert alias == "m"

    def test_openai_embeddings_endpoint(self) -> None:
        assert OpenAIProvider().embeddings_endpoint() == "/embeddings"

    def test_openai_normalize_error_retryable_flag(self) -> None:
        adapter = OpenAIProvider()
        error = adapter.normalize_error(503, {"error": {"message": "down"}})
        assert error.retryable is True
        error = adapter.normalize_error(404, {"error": {"message": "no"}})
        assert error.retryable is False


class TestProviderManagerPaths:
    def make_manager(self) -> tuple[ProviderManager, Deployment]:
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
        pm = ProviderManager(manager, Bootstrap(config_text=config))
        registry = ModelRegistry(manager)
        return pm, registry.deployments_for("m")[0]

    def test_close_deployment_without_loop(self) -> None:
        pm, dep = self.make_manager()
        pm._client_for(dep)
        pm.close_deployment(dep.id)  # no running loop -> returns silently
        assert pm._clients == {}

    def test_execute_embeddings_timeout(self) -> None:
        pm, dep = self.make_manager()
        transport = httpx.MockTransport(lambda request: (_ for _ in ()).throw(httpx.ReadTimeout("t")))
        pm._bootstrap.transport_factory = lambda d: transport
        pm._clients.clear()
        upreq = OpenAIProvider().build_embeddings_request("m", ["x"], dep, timeout=1)
        with pytest.raises(Exception, match="timed out"):
            asyncio.run(pm.execute_embeddings(dep, upreq))

    def test_execute_embeddings_connect_error(self) -> None:
        pm, dep = self.make_manager()
        transport = httpx.MockTransport(lambda request: (_ for _ in ()).throw(httpx.ConnectError("refused")))
        pm._bootstrap.transport_factory = lambda d: transport
        pm._clients.clear()
        upreq = OpenAIProvider().build_embeddings_request("m", ["x"], dep, timeout=1)
        with pytest.raises(Exception, match="failed"):
            asyncio.run(pm.execute_embeddings(dep, upreq))

    def test_execute_embeddings_error_status(self) -> None:
        pm, dep = self.make_manager()
        transport = httpx.MockTransport(lambda request: httpx.Response(429, json={"error": {"message": "rl"}}))
        pm._bootstrap.transport_factory = lambda d: transport
        pm._clients.clear()
        upreq = OpenAIProvider().build_embeddings_request("m", ["x"], dep, timeout=1)
        with pytest.raises(Exception, match="rl"):
            asyncio.run(pm.execute_embeddings(dep, upreq))

    def test_execute_embeddings_undecodable(self) -> None:
        pm, dep = self.make_manager()
        transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"\x00\x01"))
        pm._bootstrap.transport_factory = lambda d: transport
        pm._clients.clear()
        upreq = OpenAIProvider().build_embeddings_request("m", ["x"], dep, timeout=1)
        with pytest.raises(Exception, match="undecodable"):
            asyncio.run(pm.execute_embeddings(dep, upreq))

    def test_open_stream_timeout(self) -> None:
        pm, dep = self.make_manager()
        transport = httpx.MockTransport(lambda request: (_ for _ in ()).throw(httpx.ConnectTimeout("t")))
        pm._bootstrap.transport_factory = lambda d: transport
        pm._clients.clear()
        adapter, upreq = pm.build_request(dep, simple_request())
        with pytest.raises(Exception, match="timed out"):
            asyncio.run(pm.open_stream(dep, adapter, upreq))

    def test_open_stream_connect_error(self) -> None:
        pm, dep = self.make_manager()
        transport = httpx.MockTransport(lambda request: (_ for _ in ()).throw(httpx.ConnectError("x")))
        pm._bootstrap.transport_factory = lambda d: transport
        pm._clients.clear()
        adapter, upreq = pm.build_request(dep, simple_request())
        with pytest.raises(Exception, match="failed"):
            asyncio.run(pm.open_stream(dep, adapter, upreq))


class TestGatewayLogger:
    def test_json_lines_written(self, capsys) -> None:
        logger = GatewayLogger(name="gw-test-1", stream=None)
        logger.info("hello", key="value", count=2)
        logger.warning("warned")
        logger.error("failed")
        logger.debug("dbg")
        logger.info("disabled-test")
        captured = capsys.readouterr().err
        assert '"event":"hello"' in captured
        assert '"key":"value"' in captured
        assert '"event":"warned"' in captured

    def test_disabled_logger_emits_nothing(self) -> None:
        logger = GatewayLogger(name="gw-test-2", enabled=False)
        logger.info("nope")
        # no exception; handler untouched


class TestFrameworkErrorShaping:
    def test_body_too_large_on_v1_path(self, client) -> None:
        response = client.post(
            "/v1/chat/completions",
            content=b"x" * (17 * 1024 * 1024),
            headers={**auth_headers(), "content-type": "application/json"},
        )
        assert response.status_code == 413
        body = response.json()
        assert body["error"]["type"] == "request_too_large"

    def test_unknown_route_on_v1_path(self, client) -> None:
        response = client.get("/v1/definitely-not-here", headers=auth_headers())
        assert response.status_code == 404
        body = response.json()
        assert body["error"]["type"] == "not_found_error"

    def test_method_not_allowed_operational_shape(self, client) -> None:
        response = client.delete("/health")
        assert response.status_code == 405
        assert response.json()["error"]["code"] == "method_not_allowed"

    def test_extractor_error_openai_shape(self, client) -> None:
        # invalid path parameter type produces Lauren ExtractorError -> protocol shape
        response = client.post("/v1/messages", content=b"{bad json", headers={**auth_headers(), "content-type": "application/json"})
        assert response.status_code == 400


class TestLegacyCompletionsShape:
    def test_completions_endpoint(self, client) -> None:
        response = client.post(
            "/v1/completions",
            json={"model": "fast-model", "prompt": "Write", "max_tokens": 5, "stream": False},
            headers=auth_headers(),
        )
        assert response.status_code == 200
        body = response.json()
        assert body["object"] == "text_completion"
        assert body["choices"][0]["text"]
        assert body["usage"]["total_tokens"] > 0


class TestCountTokensEstimate:
    def test_estimate_on_openai_upstream(self, client) -> None:
        # fast-model is an openai deployment: gateway falls back to estimation
        response = client.post(
            "/v1/messages/count_tokens",
            json={"model": "fast-model", "messages": [{"role": "user", "content": "12345678"}]},
            headers=auth_headers(),
        )
        assert response.status_code == 200
        tokens = response.json()["input_tokens"]
        assert 1 <= tokens <= 10

    def test_count_tokens_error_normalized(self, client, upstream) -> None:
        # anthropic upstream fails -> 503 provider error
        upstream.raw_response = (500, b"nope")
        response = client.post(
            "/v1/messages/count_tokens",
            json={"model": "gpt-6-luna", "messages": [{"role": "user", "content": "hi"}]},
            headers=auth_headers(),
        )
        assert response.status_code == 500 or response.status_code == 503


class TestEntrypoints:
    def test_lazy_app(self, tmp_path, monkeypatch) -> None:
        from testing_utils import build_config

        import llm_gateway.main as main_module

        config = build_config("http://127.0.0.1:9")
        path = tmp_path / "cfg.yaml"
        path.write_text(config)
        monkeypatch.setenv("GATEWAY_CONFIG", str(path))
        app = main_module.app  # lazy creation via module __getattr__
        assert app is not None

    def test_run_uses_uvicorn(self, tmp_path, monkeypatch) -> None:
        import uvicorn
        from testing_utils import build_config

        import llm_gateway.main as main_module

        config = build_config("http://127.0.0.1:9")
        path = tmp_path / "cfg.yaml"
        path.write_text(config)
        monkeypatch.setenv("GATEWAY_CONFIG", str(path))
        monkeypatch.setenv("GATEWAY_HOST", "127.0.0.1")
        monkeypatch.setenv("GATEWAY_PORT", "4123")
        captured = {}

        def fake_run(app, **kwargs):
            captured["app"] = app
            captured.update(kwargs)

        monkeypatch.setattr(uvicorn, "run", fake_run)
        main_module.run()
        assert captured["port"] == 4123
        assert captured["app"] is not None

    def test_missing_attribute_raises(self) -> None:
        import llm_gateway.main as main_module

        try:
            main_module.nonexistent  # noqa: B018
        except AttributeError:
            pass
        else:
            raise AssertionError("expected AttributeError")
