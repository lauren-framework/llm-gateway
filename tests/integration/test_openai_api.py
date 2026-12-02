"""Integration tests: OpenAI-compatible API surface."""
from __future__ import annotations

import json

from testing_utils import auth_headers


class TestChatCompletions:
    def test_non_streaming(self, client) -> None:
        response = client.post(
            "/v1/chat/completions",
            json={"model": "fast-model", "messages": [{"role": "user", "content": "Hello"}]},
            headers=auth_headers(),
        )
        assert response.status_code == 200
        body = response.json()
        assert body["object"] == "chat.completion"
        assert body["model"] == "fast-model"
        assert body["choices"][0]["message"]["content"] == "Hello from upstream"
        assert body["choices"][0]["finish_reason"] == "stop"
        assert body["usage"]["total_tokens"] == 14

    def test_cross_protocol_anthropic_upstream(self, client, upstream) -> None:
        # OpenAI client -> anthropic upstream: canonical translation both ways.
        response = client.post(
            "/v1/chat/completions",
            json={"model": "gpt-6-luna", "messages": [{"role": "user", "content": "Hello"}]},
            headers=auth_headers(),
        )
        assert response.status_code == 200
        body = response.json()
        assert body["choices"][0]["message"]["content"] == "Hello from upstream"
        assert body["usage"]["prompt_tokens"] == 11
        sent = json.loads(upstream.requests[-1]["body"])
        assert sent["messages"][0]["content"][0]["text"] == "Hello"
        assert sent["max_tokens"] == 4096  # anthropic requires max_tokens

    def test_tool_calls_translated(self, client, upstream) -> None:
        upstream.openai_response = {
            "id": "c9",
            "object": "chat.completion",
            "created": 1,
            "model": "fast-model",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {"id": "tc1", "type": "function", "function": {"name": "lookup", "arguments": '{"q": "x"}'}}
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {"prompt_tokens": 4, "completion_tokens": 3, "total_tokens": 7},
        }
        response = client.post(
            "/v1/chat/completions",
            json={
                "model": "fast-model",
                "messages": [{"role": "user", "content": "hi"}],
                "tools": [{"type": "function", "function": {"name": "lookup", "parameters": {}}}],
            },
            headers=auth_headers(),
        )
        body = response.json()
        assert body["choices"][0]["finish_reason"] == "tool_calls"
        assert body["choices"][0]["message"]["tool_calls"][0]["function"]["name"] == "lookup"

    def test_error_from_upstream(self, client, upstream) -> None:
        upstream.openai_error = (401, {"error": {"message": "bad key", "type": "invalid_request_error"}})
        response = client.post(
            "/v1/chat/completions",
            json={"model": "fast-model", "messages": [{"role": "user", "content": "hi"}]},
            headers=auth_headers(),
        )
        assert response.status_code == 401
        assert response.json()["error"]["message"] == "bad key"

    def test_n_gt_1_rejected(self, client) -> None:
        response = client.post(
            "/v1/chat/completions",
            json={"model": "fast-model", "n": 2, "messages": [{"role": "user", "content": "hi"}]},
            headers=auth_headers(),
        )
        assert response.status_code == 400


class TestCompletions:
    def test_legacy_completion(self, client) -> None:
        response = client.post(
            "/v1/completions",
            json={"model": "fast-model", "prompt": "Once upon", "max_tokens": 12},
            headers=auth_headers(),
        )
        assert response.status_code == 200
        body = response.json()
        assert body["object"] == "text_completion"
        assert body["choices"][0]["text"] == "Hello from upstream"
        assert body["choices"][0]["finish_reason"] == "stop"

    def test_multi_prompt_rejected(self, client) -> None:
        response = client.post(
            "/v1/completions",
            json={"model": "fast-model", "prompt": ["a", "b"]},
            headers=auth_headers(),
        )
        assert response.status_code == 400


class TestEmbeddings:
    def test_embeddings(self, client, upstream) -> None:
        response = client.post(
            "/v1/embeddings",
            json={"model": "fast-model", "input": ["alpha", "beta"]},
            headers=auth_headers(),
        )
        assert response.status_code == 200
        body = response.json()
        assert body["object"] == "list"
        assert len(body["data"]) == 1
        sent = json.loads(upstream.requests[-1]["body"])
        assert sent["input"] == ["alpha", "beta"]

    def test_embeddings_unsupported_provider(self, client) -> None:
        # gpt-6-luna is an anthropic deployment: embeddings unsupported.
        response = client.post(
            "/v1/embeddings",
            json={"model": "gpt-6-luna", "input": "text"},
            headers=auth_headers(),
        )
        assert response.status_code == 400


class TestModels:
    def test_model_list(self, client) -> None:
        response = client.get("/v1/models", headers=auth_headers())
        assert response.status_code == 200
        body = response.json()
        assert body["object"] == "list"
        ids = {entry["id"] for entry in body["data"]}
        assert ids == {"gpt-6-luna", "fast-model"}

    def test_model_list_requires_auth(self, client) -> None:
        assert client.get("/v1/models").status_code == 401


class TestStreaming:
    def test_streaming_chunks_and_done(self, client) -> None:
        with client.stream(
            "POST",
            "/v1/chat/completions",
            json={
                "model": "fast-model",
                "messages": [{"role": "user", "content": "Hello"}],
                "stream": True,
                "stream_options": {"include_usage": True},
            },
            headers=auth_headers(),
        ) as response:
            assert response.headers.get("content-type", "").startswith("text/event-stream")
            lines = [line for line in response.iter_lines() if line]
        assert lines[0].startswith("data: ")
        assert 'chat.completion.chunk' in lines[0]
        assert '"content":"stream"' in "".join(lines)
        assert '"finish_reason":"stop"' in "".join(lines)
        assert '"prompt_tokens":9' in "".join(lines)
        assert lines[-1] == "data: [DONE]"

    def test_streaming_cross_protocol(self, client) -> None:
        # OpenAI streaming client, anthropic upstream.
        with client.stream(
            "POST",
            "/v1/chat/completions",
            json={
                "model": "gpt-6-luna",
                "messages": [{"role": "user", "content": "Hello"}],
                "stream": True,
            },
            headers=auth_headers(),
        ) as response:
            lines = [line for line in response.iter_lines() if line]
        text = "".join(lines)
        assert "chat.completion.chunk" in text
        assert "Hello from upstream" not in text  # streamed in deltas
        assert '"content":"stream"' in text
        assert '"content":"ing"' in text
        assert lines[-1] == "data: [DONE]"
