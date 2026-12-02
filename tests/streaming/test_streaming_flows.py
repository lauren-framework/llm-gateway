"""Streaming tests against the real mock upstream server.

These tests exercise protocol-level correctness through two real HTTP hops
(client -> gateway ASGI -> mock upstream TCP server): first-chunk timing,
incremental delivery, exact SSE framing, both event dialects, cross-protocol
translation, client-disconnect cancellation, upstream aborts and large
streams.
"""
from __future__ import annotations

import asyncio
import json
import time

from testing_utils import auth_headers


def anthropic_stream_request(model: str = "gpt-6-luna") -> dict:
    return {
        "model": model,
        "max_tokens": 64,
        "stream": True,
        "messages": [{"role": "user", "content": "Hello"}],
    }


def openai_stream_request(model: str = "fast-model") -> dict:
    return {
        "model": model,
        "messages": [{"role": "user", "content": "Hello"}],
        "stream": True,
    }


class TestFirstChunkDelivery:
    async def test_first_chunk_arrives_before_stream_completes(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import AsyncTestClient

        from llm_gateway.main import create_app

        upstream.chunk_delay = 0.25
        app = create_app(config_text=make_config())
        async with AsyncTestClient(app) as client:
            start = time.monotonic()
            first_line = None
            async with client.stream("POST", "/v1/messages", json=anthropic_stream_request(), headers=auth_headers()) as response:
                assert response.status_code == 200
                async for line in response.aiter_lines():
                    if line:
                        first_line = line
                        break
            ttft = time.monotonic() - start
            # The full stream would take ~1.75s; the first frame must be well before.
            assert ttft < 1.0, f"first chunk took {ttft:.2f}s - gateway is buffering"
            assert first_line.startswith("event: message_start")
        upstream.chunk_delay = 0.0

    async def test_chunks_arrive_incrementally(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import AsyncTestClient

        from llm_gateway.main import create_app

        upstream.chunk_delay = 0.15
        app = create_app(config_text=make_config())
        async with AsyncTestClient(app) as client:
            stamps = []
            async with client.stream("POST", "/v1/messages", json=anthropic_stream_request(), headers=auth_headers()) as response:
                async for line in response.aiter_lines():
                    if line:
                        stamps.append(time.monotonic())
            assert len(stamps) >= 5
            span = stamps[-1] - stamps[0]
            assert span > 0.3, "all chunks arrived at once - gateway is buffering"
        upstream.chunk_delay = 0.0


class TestSSEFormatting:
    async def test_anthropic_event_framing_exact(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import AsyncTestClient

        from llm_gateway.main import create_app

        app = create_app(config_text=make_config())
        async with AsyncTestClient(app) as client:
            async with client.stream("POST", "/v1/messages", json=anthropic_stream_request(), headers=auth_headers()) as response:
                body = b"".join([chunk async for chunk in response.aiter_bytes()])
        text = body.decode()
        # every frame is "event: <name>\ndata: <json>\n\n"
        frames = [f for f in text.split("\n\n") if f.strip()]
        assert len(frames) >= 6
        for frame in frames:
            lines = frame.split("\n")
            assert lines[0].startswith("event: ")
            assert lines[1].startswith("data: ")
            json.loads(lines[1][6:])
        assert text.count("\n\n") >= len(frames)  # SSE boundaries preserved

    async def test_openai_framing_with_done_sentinel(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import AsyncTestClient

        from llm_gateway.main import create_app

        app = create_app(config_text=make_config())
        async with AsyncTestClient(app) as client:
            async with client.stream("POST", "/v1/chat/completions", json=openai_stream_request(), headers=auth_headers()) as response:
                assert response.headers.get("content-type", "").startswith("text/event-stream")
                lines = [line async for line in response.aiter_lines() if line]
        assert lines[0].startswith("data: ")
        first = json.loads(lines[0][6:])
        assert first["object"] == "chat.completion.chunk"
        assert first["model"] == "fast-model"
        assert lines[-1] == "data: [DONE]"
        assert any('"finish_reason":"stop"' in line for line in lines)


class TestCrossProtocolStreaming:
    async def test_openai_upstream_to_anthropic_client(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import AsyncTestClient

        from llm_gateway.main import create_app

        app = create_app(config_text=make_config())
        async with AsyncTestClient(app) as client:
            async with client.stream(
                "POST", "/v1/messages", json=anthropic_stream_request("fast-model"), headers=auth_headers()
            ) as response:
                lines = [line async for line in response.aiter_lines() if line]
        events = [line.removeprefix("event: ") for line in lines if line.startswith("event: ")]
        assert events == [
            "message_start",
            "content_block_start",
            "content_block_delta",
            "content_block_delta",
            "content_block_stop",
            "message_delta",
            "message_stop",
        ]
        data = [json.loads(line[6:]) for line in lines if line.startswith("data: ")]
        start = data[0]["message"]
        assert start["model"] == "fast-model"
        # OpenAI upstreams announce usage only at the end: message_start has zeros,
        # message_delta carries the real accounting.
        assert start["usage"]["input_tokens"] == 0
        deltas = [d for d in data if d.get("type") == "content_block_delta"]
        assert "".join(d["delta"]["text"] for d in deltas) == "streaming"
        delta_event = next(d for d in data if d.get("type") == "message_delta")
        assert delta_event["usage"]["input_tokens"] == 9
        assert delta_event["usage"]["output_tokens"] == 2

    async def test_anthropic_upstream_to_openai_client(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import AsyncTestClient

        from llm_gateway.main import create_app

        app = create_app(config_text=make_config())
        async with AsyncTestClient(app) as client:
            async with client.stream(
                "POST", "/v1/chat/completions", json=openai_stream_request("gpt-6-luna"), headers=auth_headers()
            ) as response:
                lines = [line async for line in response.aiter_lines() if line]
        chunks = [json.loads(line[6:]) for line in lines[:-1]]
        assert lines[-1] == "data: [DONE]"
        assert chunks[0]["choices"][0]["delta"]["role"] == "assistant"
        text = "".join(c["choices"][0]["delta"].get("content") or "" for c in chunks if c["choices"])
        assert text == "streaming"
        final = [c for c in chunks if c["choices"] and c["choices"][0]["finish_reason"]]
        assert final and final[0]["choices"][0]["finish_reason"] == "stop"


class TestClientDisconnect:
    async def test_disconnect_cancels_upstream(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import AsyncTestClient

        from llm_gateway.main import create_app

        upstream.chunk_delay = 0.2
        app = create_app(config_text=make_config())
        async with AsyncTestClient(app) as client:
            async with client.stream("POST", "/v1/messages", json=anthropic_stream_request(), headers=auth_headers()) as response:
                async for line in response.aiter_lines():
                    if line:
                        break  # abandon after the first chunk
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not upstream.client_disconnects:
            await asyncio.sleep(0.05)
        assert upstream.client_disconnects, "upstream request was not cancelled"
        assert not upstream.stream_completions, "upstream ran to completion despite client disconnect"
        upstream.chunk_delay = 0.0

    async def test_disconnect_propagates_to_openai_upstream(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import AsyncTestClient

        from llm_gateway.main import create_app

        upstream.chunk_delay = 0.2
        app = create_app(config_text=make_config())
        async with AsyncTestClient(app) as client:
            async with client.stream("POST", "/v1/chat/completions", json=openai_stream_request(), headers=auth_headers()) as response:
                async for line in response.aiter_lines():
                    if line:
                        break
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not upstream.client_disconnects:
            await asyncio.sleep(0.05)
        assert upstream.client_disconnects
        upstream.chunk_delay = 0.0


class TestUpstreamDisconnect:
    async def test_upstream_abort_yields_error_event(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import AsyncTestClient

        from llm_gateway.main import create_app

        upstream.openai_stream_chunks = [
            {"id": "c1", "object": "chat.completion.chunk", "model": "fast-model",
             "choices": [{"index": 0, "delta": {"role": "assistant", "content": "par"}, "finish_reason": None}]},
            "__ABORT__",
        ]
        app = create_app(config_text=make_config())
        async with AsyncTestClient(app) as client:
            async with client.stream("POST", "/v1/chat/completions", json=openai_stream_request(), headers=auth_headers()) as response:
                lines = [line async for line in response.aiter_lines() if line]
        # the client gets a structured error frame instead of a silent hang
        assert any('"error"' in line for line in lines)
        assert lines[-1] == "data: [DONE]"

    async def test_upstream_abort_anthropic_client(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import AsyncTestClient

        from llm_gateway.main import create_app

        upstream.openai_stream_chunks = [
            {"id": "c1", "object": "chat.completion.chunk", "model": "fast-model",
             "choices": [{"index": 0, "delta": {"role": "assistant", "content": "par"}, "finish_reason": None}]},
            "__ABORT__",
        ]
        app = create_app(config_text=make_config())
        async with AsyncTestClient(app) as client:
            async with client.stream(
                "POST", "/v1/messages", json=anthropic_stream_request("fast-model"), headers=auth_headers()
            ) as response:
                lines = [line async for line in response.aiter_lines() if line]
        text = "\n".join(lines)
        assert "event: error" in text
        assert text.index("content_block_delta") < text.index("event: error")


class TestIncompleteStreams:
    async def test_upstream_ends_without_stop_event(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import AsyncTestClient

        from llm_gateway.main import create_app

        # Anthropic upstream ends after content without message_stop: the
        # gateway synthesizes the terminal accounting event.
        upstream.anthropic_stream_events = [
            ("message_start", {"type": "message_start", "message": {
                "id": "m1", "type": "message", "role": "assistant", "model": "up",
                "usage": {"input_tokens": 7}}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "cut"}}),
        ]
        app = create_app(config_text=make_config())
        async with AsyncTestClient(app) as client:
            async with client.stream("POST", "/v1/messages", json=anthropic_stream_request(), headers=auth_headers()) as response:
                lines = [line async for line in response.aiter_lines() if line]
        events = [line.removeprefix("event: ") for line in lines if line.startswith("event: ")]
        assert events[-1] == "message_stop"
        assert "message_delta" in events


class TestLargeStreams:
    async def test_thousand_chunk_stream_without_buffering(self, upstream, upstream_server, make_config) -> None:
        from lauren.testing import AsyncTestClient

        from llm_gateway.main import create_app

        upstream.openai_stream_chunks = [
            {"id": "big", "object": "chat.completion.chunk", "model": "fast-model",
             "choices": [{"index": 0, "delta": {"content": f"t{i},"}, "finish_reason": None}]}
            for i in range(1000)
        ] + [
            {"id": "big", "object": "chat.completion.chunk", "model": "fast-model",
             "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            "[DONE]",
        ]
        app = create_app(config_text=make_config())
        async with AsyncTestClient(app) as client:
            async with client.stream("POST", "/v1/chat/completions", json=openai_stream_request(), headers=auth_headers()) as response:
                lines = [line async for line in response.aiter_lines() if line and line != "data: [DONE]"]
        chunks = [json.loads(line[6:]) for line in lines]
        text = "".join(c["choices"][0]["delta"].get("content") or "" for c in chunks if c["choices"])
        assert text.count(",") == 1000
        assert text.startswith("t0,t1,")
