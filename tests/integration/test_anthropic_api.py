"""Integration tests: Anthropic Messages API surface."""
from __future__ import annotations

import json

from testing_utils import MASTER_KEY, auth_headers


class TestMessages:
    def test_non_streaming_message(self, client) -> None:
        response = client.post(
            "/v1/messages",
            json={"model": "gpt-6-luna", "max_tokens": 64, "messages": [{"role": "user", "content": "Hello"}]},
            headers={"x-api-key": MASTER_KEY, "anthropic-version": "2023-06-01"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["type"] == "message"
        assert body["role"] == "assistant"
        assert body["model"] == "gpt-6-luna"  # alias restored
        assert body["content"][0]["type"] == "text"
        assert body["stop_reason"] == "end_turn"
        assert body["usage"]["input_tokens"] == 11
        assert body["usage"]["output_tokens"] == 7
        assert response.headers.get("x-request-id")

    def test_system_prompt_forwarded(self, client, upstream) -> None:
        response = client.post(
            "/v1/messages",
            json={
                "model": "gpt-6-luna",
                "max_tokens": 32,
                "system": "Be terse.",
                "messages": [{"role": "user", "content": "Hi"}],
            },
            headers=auth_headers(),
        )
        assert response.status_code == 200
        sent = json.loads(upstream.requests[-1]["body"])
        assert sent["system"] == "Be terse."

    def test_tool_use_round_trip(self, client, upstream) -> None:
        upstream.anthropic_response = {
            "id": "msg_t",
            "type": "message",
            "role": "assistant",
            "model": "gpt-6-luna",
            "content": [{"type": "tool_use", "id": "tu_1", "name": "get_weather", "input": {"city": "Paris"}}],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 10, "output_tokens": 6},
        }
        response = client.post(
            "/v1/messages",
            json={
                "model": "gpt-6-luna",
                "max_tokens": 64,
                "tools": [{"name": "get_weather", "input_schema": {"type": "object"}}],
                "messages": [{"role": "user", "content": "Weather?"}],
            },
            headers=auth_headers(),
        )
        body = response.json()
        assert body["stop_reason"] == "tool_use"
        assert body["content"][0]["type"] == "tool_use"
        # follow-up with the tool result reaches upstream as a tool_result block
        follow_up = client.post(
            "/v1/messages",
            json={
                "model": "gpt-6-luna",
                "max_tokens": 64,
                "messages": [
                    {"role": "user", "content": "Weather?"},
                    {"role": "assistant", "content": [{"type": "tool_use", "id": "tu_1", "name": "get_weather", "input": {}}]},
                    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu_1", "content": "20C"}]},
                ],
            },
            headers=auth_headers(),
        )
        assert follow_up.status_code == 200
        sent = json.loads(upstream.requests[-1]["body"])
        assert sent["messages"][2]["content"][0]["type"] == "tool_result"

    def test_upstream_error_passthrough_shape(self, client, upstream) -> None:
        upstream.anthropic_error = (400, {"type": "error", "error": {"type": "invalid_request_error", "message": "bad field"}})
        response = client.post(
            "/v1/messages",
            json={"model": "gpt-6-luna", "max_tokens": 8, "messages": [{"role": "user", "content": "x"}]},
            headers=auth_headers(),
        )
        assert response.status_code == 400
        body = response.json()
        assert body["type"] == "error"
        assert body["error"]["type"] == "invalid_request_error"

    def test_rate_limit_shape(self, client, upstream) -> None:
        upstream.anthropic_error = (429, {"type": "error", "error": {"type": "rate_limit_error", "message": "slow"}})
        response = client.post(
            "/v1/messages",
            json={"model": "gpt-6-luna", "max_tokens": 8, "messages": [{"role": "user", "content": "x"}]},
            headers=auth_headers(),
        )
        assert response.status_code == 429
        assert response.json()["error"]["type"] == "rate_limit_error"

    def test_count_tokens(self, client, upstream) -> None:
        response = client.post(
            "/v1/messages/count_tokens",
            json={"model": "gpt-6-luna", "messages": [{"role": "user", "content": "Hello"}]},
            headers=auth_headers(),
        )
        assert response.status_code == 200
        assert response.json() == {"input_tokens": 42}
        assert upstream.requests[-1]["path"].endswith("/v1/messages/count_tokens")

    def test_malformed_json_body(self, client) -> None:
        response = client.post(
            "/v1/messages",
            content=b"{not json",
            headers={"x-api-key": MASTER_KEY, "content-type": "application/json"},
        )
        assert response.status_code == 400
        assert response.json()["type"] == "error"

    def test_non_object_body(self, client) -> None:
        response = client.post(
            "/v1/messages",
            content=b"[1,2,3]",
            headers={"x-api-key": MASTER_KEY, "content-type": "application/json"},
        )
        assert response.status_code == 400

    def test_unknown_model_anthropic_shape(self, client) -> None:
        response = client.post(
            "/v1/messages",
            json={"model": "ghost", "max_tokens": 8, "messages": [{"role": "user", "content": "x"}]},
            headers=auth_headers(),
        )
        assert response.status_code == 404
        body = response.json()
        assert body["type"] == "error"
        assert body["error"]["type"] == "not_found_error"

    def test_missing_messages_rejected(self, client) -> None:
        response = client.post(
            "/v1/messages",
            json={"model": "gpt-6-luna", "max_tokens": 8},
            headers=auth_headers(),
        )
        assert response.status_code == 400
        assert response.json()["error"]["type"] == "invalid_request_error"


class TestStreaming:
    def test_streaming_event_sequence(self, client) -> None:
        with client.stream(
            "POST",
            "/v1/messages",
            json={
                "model": "gpt-6-luna",
                "max_tokens": 32,
                "stream": True,
                "messages": [{"role": "user", "content": "Hello"}],
            },
            headers=auth_headers(),
        ) as response:
            assert response.status_code == 200
            assert response.headers.get("content-type", "").startswith("text/event-stream")
            lines = list(response.iter_lines())
        text = "\n".join(lines)
        for event in ("message_start", "content_block_start", "content_block_delta", "content_block_stop", "message_delta", "message_stop"):
            assert f"event: {event}" in text
        # model alias rewritten, upstream usage preserved
        assert '"model":"gpt-6-luna"' in text
        assert '"input_tokens":13' in text
        assert '"output_tokens":4' in text
        assert '"text":"stream"' in text  # incremental deltas
        assert '"text":"ing"' in text

    def test_streaming_usage_via_metrics(self, client, app) -> None:
        import asyncio

        with client.stream(
            "POST",
            "/v1/messages",
            json={
                "model": "gpt-6-luna",
                "max_tokens": 32,
                "stream": True,
                "messages": [{"role": "user", "content": "Hello"}],
            },
            headers=auth_headers(),
        ) as response:
            list(response.iter_lines())
        from llm_gateway.core.metrics import MetricsManager

        metrics = asyncio.run(app.container.resolve(MetricsManager))
        snapshot = metrics.snapshot()
        assert snapshot["tokens"].get("gpt-6-luna|input") == 13
        assert snapshot["tokens"].get("gpt-6-luna|output") == 4
        assert "gpt-6-luna|anthropic|200" in snapshot["requests_total"]
