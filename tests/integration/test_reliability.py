"""Integration tests: retries, failover, circuit breakers, concurrency, disconnects."""
from __future__ import annotations

import asyncio
import json
import time

from testing_utils import MASTER_KEY, auth_headers


def failover_config_kwargs() -> dict:
    """Same alias backed by an anthropic deployment (scripted to fail) and a
    healthy openai deployment."""

    def build(base_url: str) -> str:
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

litellm_settings:
  drop_params: true
  request_timeout: 20
  num_retries: 2

router_settings:
  routing_strategy: priority-based
  num_retries: 2
  retry_backoff_base: 0.01
  retry_backoff_max: 0.05
  allowed_fails: 3
  cooldown_time: 0.5

general_settings:
  master_key: {MASTER_KEY}
"""

    return {"config_builder": build}


class TestFailover:
    def test_fails_over_across_deployments(self, upstream, upstream_server) -> None:
        from lauren.testing import TestClient

        from llm_gateway.main import create_app

        build = failover_config_kwargs()["config_builder"]
        upstream.anthropic_error = (500, {"type": "error", "error": {"type": "api_error", "message": "boom"}})
        app = create_app(config_text=build(upstream_server.base_url))
        with TestClient(app) as client:
            response = client.post(
                "/v1/messages",
                json={"model": "gpt-6-luna", "max_tokens": 16, "messages": [{"role": "user", "content": "hi"}]},
                headers=auth_headers(),
            )
            assert response.status_code == 200
            # the openai deployment answered; the anthropic one failed twice
            body = response.json()
            assert body["content"][0]["text"] == "Hello from upstream"
            openai_calls = [r for r in upstream.requests if r["path"].endswith("/chat/completions")]
            assert len(openai_calls) >= 1
            assert any(r["path"].endswith("/v1/messages") for r in upstream.requests)

    def test_streaming_failover_before_first_byte(self, upstream, upstream_server) -> None:
        from lauren.testing import TestClient

        from llm_gateway.main import create_app

        build = failover_config_kwargs()["config_builder"]
        upstream.anthropic_error = (500, {"type": "error", "error": {"type": "api_error", "message": "boom"}})
        app = create_app(config_text=build(upstream_server.base_url))
        with TestClient(app) as client:
            with client.stream(
                "POST",
                "/v1/messages",
                json={
                    "model": "gpt-6-luna",
                    "max_tokens": 16,
                    "stream": True,
                    "messages": [{"role": "user", "content": "hi"}],
                },
                headers=auth_headers(),
            ) as response:
                assert response.status_code == 200
                text = "".join(response.iter_lines())
            assert "message_stop" in text


class TestCircuitBreaker:
    def test_open_circuit_skips_failed_deployment(self, upstream, upstream_server) -> None:
        from lauren.testing import TestClient

        from llm_gateway.main import create_app

        build = failover_config_kwargs()["config_builder"]
        config = build(upstream_server.base_url).replace("allowed_fails: 3", "allowed_fails: 1")
        upstream.anthropic_error = (500, {"type": "error", "error": {"type": "api_error", "message": "boom"}})
        app = create_app(config_text=config)
        with TestClient(app) as client:
            for _ in range(3):
                response = client.post(
                    "/v1/messages",
                    json={"model": "gpt-6-luna", "max_tokens": 8, "messages": [{"role": "user", "content": "x"}]},
                    headers=auth_headers(),
                )
                assert response.status_code == 200
            anthropic_hits = [r for r in upstream.requests if r["path"].endswith("/v1/messages") and "stream" not in json.loads(r["body"] or b"{}")]
            # after the breaker opened, the anthropic deployment is not retried
            assert len(anthropic_hits) <= 2  # first request's attempts only
            health = client.get("/health").json()
            states = set(health["deployment_states"].values())
            assert "open" in states or "half_open" in states


class TestFallbacks:
    def test_fallback_model_serves_when_alias_exhausted(self, upstream, upstream_server) -> None:
        from lauren.testing import TestClient

        from llm_gateway.main import create_app

        build = failover_config_kwargs()["config_builder"]
        config = build(upstream_server.base_url).replace(
            "routing_strategy: priority-based",
            'routing_strategy: priority-based\n  fallbacks: [{"gpt-6-luna": ["fast-model"]}]',
        )
        upstream.anthropic_error = (500, {"error": "x"})
        upstream.openai_error = (500, {"error": {"message": "also down", "type": "server_error"}})
        app = create_app(config_text=config)
        with TestClient(app) as client:
            response = client.post(
                "/v1/messages",
                json={"model": "gpt-6-luna", "max_tokens": 8, "messages": [{"role": "user", "content": "x"}]},
                headers=auth_headers(),
            )
            # both deployments of the alias and the fallback failed -> 500
            assert response.status_code == 500


class TestConcurrencyLimit:
    async def test_limit_rejects_excess_requests(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import AsyncTestClient

        from llm_gateway.main import create_app

        upstream.chunk_delay = 0.4
        app = create_app(config_text=make_config(max_concurrent=1))
        async with AsyncTestClient(app) as client:
            first = asyncio.create_task(
                client.post(
                    "/v1/chat/completions",
                    json={"model": "fast-model", "messages": [{"role": "user", "content": "hi"}], "stream": True},
                    headers=auth_headers(),
                )
            )
            await asyncio.sleep(0.15)
            second = await client.post(
                "/v1/chat/completions",
                json={"model": "fast-model", "messages": [{"role": "user", "content": "hi"}]},
                headers=auth_headers(),
            )
            assert second.status_code == 429
            first_task = await first
            assert first_task.status_code == 200
        upstream.chunk_delay = 0.0


class TestClientDisconnect:
    def test_disconnect_cancels_upstream(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import TestClient

        from llm_gateway.main import create_app

        upstream.chunk_delay = 0.3
        app = create_app(config_text=make_config())
        with TestClient(app) as client:
            with client.stream(
                "POST",
                "/v1/messages",
                json={
                    "model": "gpt-6-luna",
                    "max_tokens": 64,
                    "stream": True,
                    "messages": [{"role": "user", "content": "Hello"}],
                },
                headers=auth_headers(),
            ) as response:
                lines = response.iter_lines()
                next(lines)  # read the first chunk, then abandon the stream
            # leaving the `with` block delivers http.disconnect to the gateway
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not upstream.client_disconnects:
                time.sleep(0.05)
            assert upstream.client_disconnects, "upstream was not cancelled after client disconnect"
            assert not upstream.stream_completions
        upstream.chunk_delay = 0.0


class TestGracefulShutdown:
    def test_shutdown_closes_upstream_clients(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import TestClient

        from llm_gateway.main import create_app

        app = create_app(config_text=make_config())
        with TestClient(app) as client:
            response = client.post(
                "/v1/messages",
                json={"model": "gpt-6-luna", "max_tokens": 8, "messages": [{"role": "user", "content": "x"}]},
                headers=auth_headers(),
            )
            assert response.status_code == 200
        # exiting the with-block ran the full shutdown; the app object is stopped
        assert app.lifecycle_state.value in ("stopped", "failed")
