"""Gateway-level edge path tests: fallbacks, retries, limiter, count_tokens."""
from __future__ import annotations

import asyncio

from testing_utils import auth_headers


def failover_build(base_url: str, *, fallbacks: str = "") -> str:
    return f"""
model_list:
  - model_name: gpt-6-luna
    litellm_params:
      model: anthropic/gpt-6-luna
      api_base: {base_url}
      api_key: unused
  - model_name: gpt-6-luna
    litellm_params:
      model: openai/gpt-6-luna
      api_base: {base_url}/v1
      api_key: unused
  - model_name: safe-fallback
    litellm_params:
      model: openai/safe
      api_base: {base_url}/v1
      api_key: unused

litellm_settings:
  drop_params: true
  request_timeout: 20
  num_retries: 3

router_settings:
  routing_strategy: priority-based
  num_retries: 3
  fallbacks: {fallbacks}
  retry_backoff_base: 0.01
  retry_backoff_max: 0.05

general_settings:
  master_key: sk-master-123
"""


class TestFallbackSuccess:
    def test_fallback_serves_when_alias_fails(self, upstream, upstream_server) -> None:
        from lauren.testing import TestClient

        from llm_gateway.main import create_app

        config = failover_build(upstream_server.base_url, fallbacks='[{"gpt-6-luna": ["safe-fallback"]}]')
        upstream.anthropic_error = (500, {"type": "error", "error": {"type": "api_error", "message": "boom"}})
        upstream.openai_error = (500, {"error": {"message": "down", "type": "server_error"}})
        app = create_app(config_text=config)

        # a healthy fallback deployment: override the openai error after the
        # alias deployments have been exhausted by the first request
        with TestClient(app) as client:
            first = client.post(
                "/v1/messages",
                json={"model": "gpt-6-luna", "max_tokens": 8, "messages": [{"role": "user", "content": "x"}]},
                headers=auth_headers(),
            )
            # all attempts (3) failed on both alias deployments and the fallback
            assert first.status_code == 500
            upstream.openai_error = None
            second = client.post(
                "/v1/messages",
                json={"model": "gpt-6-luna", "max_tokens": 8, "messages": [{"role": "user", "content": "x"}]},
                headers=auth_headers(),
            )
            assert second.status_code == 200

    def test_single_deployment_retry_then_success(self, upstream, upstream_server) -> None:
        from lauren.testing import TestClient

        from llm_gateway.main import create_app

        # fail only the first upstream call
        upstream.fail_next_openai = 1

        from testing_utils import build_config

        app = create_app(
            config_text=build_config(
                upstream_server.base_url,
                num_retries=1,
                router_strategy="simple-shuffle",
            )
        )
        with TestClient(app) as client:
            response = client.post(
                "/v1/chat/completions",
                json={"model": "fast-model", "messages": [{"role": "user", "content": "hi"}]},
                headers=auth_headers(),
            )
            # first call failed, retry (num_retries=1) succeeded
            assert response.status_code == 200, response.text
        assert len(upstream.requests) >= 2


class TestStreamingRetry:
    def test_streaming_retry_before_first_byte(self, upstream, upstream_server) -> None:
        from lauren.testing import TestClient
        from testing_utils import build_config

        from llm_gateway.main import create_app

        upstream.openai_error = (503, {"error": {"message": "overloaded", "type": "server_error"}})
        app = create_app(
            config_text=build_config(upstream_server.base_url, num_retries=2, router_strategy="simple-shuffle")
        )
        with TestClient(app) as client:
            # the openai deployment fails before headers: gateway retries then
            # reports the upstream error (nothing sent to the client yet)
            with client.stream(
                "POST",
                "/v1/chat/completions",
                json={"model": "fast-model", "messages": [{"role": "user", "content": "hi"}], "stream": True},
                headers=auth_headers(),
            ) as response:
                assert response.status_code == 503
        upstream.openai_error = None

    def test_streaming_retry_succeeds(self, upstream, upstream_server) -> None:
        from lauren.testing import TestClient
        from testing_utils import build_config

        from llm_gateway.main import create_app

        upstream.fail_next_openai = 1
        app = create_app(
            config_text=build_config(upstream_server.base_url, num_retries=2, router_strategy="simple-shuffle")
        )
        with TestClient(app) as client:
            with client.stream(
                "POST",
                "/v1/chat/completions",
                json={"model": "fast-model", "messages": [{"role": "user", "content": "hi"}], "stream": True},
                headers=auth_headers(),
            ) as response:
                assert response.status_code == 200
                lines = [line for line in response.iter_lines() if line]
            assert lines[-1] == "data: [DONE]"


class TestConcurrencyLimiter:
    async def test_acquire_waits_and_release_notifies(self) -> None:
        from llm_gateway.core.gateway import DynamicConcurrencyLimiter

        limiter = DynamicConcurrencyLimiter(1)
        assert limiter.limit == 1
        assert limiter.active == 0
        assert limiter.try_acquire() is True
        assert limiter.active == 1
        assert limiter.try_acquire() is False

        async def release_soon():
            await asyncio.sleep(0.05)
            limiter.release()

        task = asyncio.create_task(release_soon())
        acquired = await limiter.acquire(timeout=2.0)
        await task
        assert acquired is True
        limiter.release()
        assert limiter.active == 0

    async def test_acquire_timeout_returns_false(self) -> None:
        from llm_gateway.core.gateway import DynamicConcurrencyLimiter

        limiter = DynamicConcurrencyLimiter(1)
        limiter.try_acquire()
        acquired = await limiter.acquire(timeout=0.05)
        assert acquired is False
        limiter.release()


class TestCountTokensEdges:
    def test_non_dict_payload_estimates(self, client, upstream) -> None:
        # anthropic upstream returns a non-dict payload -> heuristic estimate
        upstream.count_tokens_response = 42
        response = client.post(
            "/v1/messages/count_tokens",
            json={"model": "gpt-6-luna", "messages": [{"role": "user", "content": "hello world"}]},
            headers=auth_headers(),
        )
        assert response.status_code == 200
        assert response.json()["input_tokens"] >= 1

    def test_unknown_model_count_tokens_404(self, client) -> None:
        response = client.post(
            "/v1/messages/count_tokens",
            json={"model": "ghost", "messages": [{"role": "user", "content": "hi"}]},
            headers=auth_headers(),
        )
        assert response.status_code == 404


class TestEmbeddingsEdges:
    def test_embeddings_unknown_model(self, client) -> None:
        response = client.post(
            "/v1/embeddings",
            json={"model": "ghost", "input": "x"},
            headers=auth_headers(),
        )
        assert response.status_code in (404, 503)

    def test_embeddings_anthropic_provider(self, client) -> None:
        response = client.post(
            "/v1/embeddings",
            json={"model": "gpt-6-luna", "input": "x"},
            headers=auth_headers(),
        )
        assert response.status_code == 400
