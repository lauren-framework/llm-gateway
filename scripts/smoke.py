"""Smoke test: build the full app and exercise it end-to-end via mock transport."""
import json
import sys

sys.path.insert(0, "src")

import httpx

from llm_gateway.main import create_app

CONFIG = """
model_list:
  - model_name: gpt-6-luna
    litellm_params:
      model: anthropic/gpt-6-luna
      api_base: http://upstream.test
      api_key: unused
  - model_name: fast-model
    litellm_params:
      model: openai/fast-model
      api_base: http://upstream.test/v1
      api_key: unused

litellm_settings:
  drop_params: true
  request_timeout: 30
  num_retries: 1

general_settings:
  master_key: sk-master
"""

calls = []


def mock_handler(request: httpx.Request) -> httpx.Response:
    calls.append((request.url.path, request.headers.get("x-api-key"), request.headers.get("authorization")))
    path = request.url.path
    if path.endswith("/v1/messages"):
        payload = json.loads(request.content)
        if payload.get("stream"):
            lines = [
                'event: message_start\ndata: {"type":"message_start","message":{"id":"msg_1","model":"gpt-6-luna","usage":{"input_tokens":12,"output_tokens":0}}}\n\n',
                'event: content_block_start\ndata: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}\n\n',
                'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Hello"}}\n\n',
                'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":" world"}}\n\n',
                'event: content_block_stop\ndata: {"type":"content_block_stop","index":0}\n\n',
                'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn","stop_sequence":null},"usage":{"output_tokens":3}}\n\n',
                'event: message_stop\ndata: {"type":"message_stop"}\n\n',
            ]
            return httpx.Response(200, content="".join(lines).encode(), headers={"content-type": "text/event-stream", "request-id": "req-9"})
        return httpx.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "gpt-6-luna",
            "content": [{"type": "text", "text": "Hello!"}],
            "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 5},
        })
    if path.endswith("/chat/completions"):
        payload = json.loads(request.content)
        if payload.get("stream"):
            lines = [
                'data: {"id":"c1","object":"chat.completion.chunk","model":"fast-model","choices":[{"index":0,"delta":{"role":"assistant","content":""},"finish_reason":null}]}\n\n',
                'data: {"id":"c1","object":"chat.completion.chunk","model":"fast-model","choices":[{"index":0,"delta":{"content":"Hi"},"finish_reason":null}]}\n\n',
                'data: {"id":"c1","object":"chat.completion.chunk","model":"fast-model","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n',
                'data: {"id":"c1","object":"chat.completion.chunk","model":"fast-model","choices":[],"usage":{"prompt_tokens":7,"completion_tokens":2,"total_tokens":9}}\n\n',
                "data: [DONE]\n\n",
            ]
            return httpx.Response(200, content="".join(lines).encode(), headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json={
            "id": "c1", "object": "chat.completion", "created": 1700000000, "model": "fast-model",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "Hi there"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9},
        })
    if path.endswith("/count_tokens"):
        return httpx.Response(200, json={"input_tokens": 42})
    return httpx.Response(404, json={"error": {"message": "not found", "type": "not_found_error"}})


def main() -> None:
    app = create_app(config_text=CONFIG, transport_factory=lambda deployment: httpx.MockTransport(mock_handler))
    from lauren.testing import TestClient

    with TestClient(app) as client:
        r = client.get("/")
        print("root:", r.status_code, r.json())
        assert r.status_code == 200

        r = client.get("/health")
        print("health:", r.status_code, r.json()["status"])

        # Anthropic non-streaming
        r = client.post(
            "/v1/messages",
            json={"model": "gpt-6-luna", "max_tokens": 64, "messages": [{"role": "user", "content": "Hello"}]},
            headers={"x-api-key": "sk-master", "anthropic-version": "2023-06-01"},
        )
        print("messages:", r.status_code, json.dumps(r.json())[:160])
        assert r.status_code == 200
        assert r.json()["content"][0]["text"] == "Hello!"
        assert r.json()["usage"]["input_tokens"] == 10
        assert r.headers.get("x-request-id")

        # Anthropic streaming
        with client.stream(
            "POST", "/v1/messages",
            json={"model": "gpt-6-luna", "max_tokens": 64, "stream": True,
                  "messages": [{"role": "user", "content": "Hello"}]},
            headers={"authorization": "Bearer sk-master"},
        ) as s:
            events = list(s.iter_lines())
        print("stream events:", len(events))
        assert any("message_start" in e for e in events)
        assert any("Hello" in e for e in events)
        assert any("message_stop" in e for e in events)

        # OpenAI non-streaming (anthropic upstream -> openai client!)
        r = client.post(
            "/v1/chat/completions",
            json={"model": "gpt-6-luna", "messages": [{"role": "user", "content": "Hello"}]},
            headers={"authorization": "Bearer sk-master"},
        )
        print("chat via anthropic upstream:", r.status_code, json.dumps(r.json())[:160])
        assert r.status_code == 200
        assert r.json()["choices"][0]["message"]["content"] == "Hello!"
        assert r.json()["usage"]["prompt_tokens"] == 10

        # OpenAI streaming via openai upstream
        with client.stream(
            "POST", "/v1/chat/completions",
            json={"model": "fast-model", "messages": [{"role": "user", "content": "Hello"}], "stream": True,
                  "stream_options": {"include_usage": True}},
            headers={"authorization": "Bearer sk-master"},
        ) as s:
            events = list(s.iter_lines())
        print("openai stream events:", len(events))
        assert any("chat.completion.chunk" in e for e in events)
        assert any("Hi" in e for e in events)
        assert "data: [DONE]" in events

        # count tokens
        r = client.post(
            "/v1/messages/count_tokens",
            json={"model": "gpt-6-luna", "messages": [{"role": "user", "content": "Hello"}]},
            headers={"x-api-key": "sk-master"},
        )
        print("count_tokens:", r.status_code, r.json())
        assert r.json()["input_tokens"] == 42

        # auth failures
        r = client.post("/v1/messages", json={"model": "gpt-6-luna", "max_tokens": 10, "messages": [{"role": "user", "content": "x"}]})
        print("no auth:", r.status_code, r.text[:120])
        assert r.status_code == 401
        assert "authentication_error" in r.text

        r = client.get("/v1/models", headers={"authorization": "Bearer sk-master"})
        print("models:", r.status_code, [m["id"] for m in r.json()["data"]])
        assert {m["id"] for m in r.json()["data"]} == {"gpt-6-luna", "fast-model"}

        # unknown model
        r = client.post(
            "/v1/chat/completions",
            json={"model": "nope", "messages": [{"role": "user", "content": "x"}]},
            headers={"authorization": "Bearer sk-master"},
        )
        print("unknown model:", r.status_code, r.text[:120])
        assert r.status_code == 404

        # metrics + config (admin)
        r = client.get("/metrics", headers={"authorization": "Bearer sk-master"})
        print("metrics:", r.status_code, "llm_gateway_requests_total" in r.text)
        assert "llm_gateway_requests_total" in r.text
        r = client.get("/metrics")  # anonymous -> denied
        print("metrics anon:", r.status_code)
        assert r.status_code == 401
        r = client.get("/config", headers={"authorization": "Bearer sk-master"})
        cfg_text = r.text
        assert "unused" not in cfg_text and "sk-master" not in cfg_text
        print("config redacted OK")

        # openapi
        r = client.get("/openapi.json")
        assert r.status_code == 200

    print("SMOKE OK")


if __name__ == "__main__":
    main()
