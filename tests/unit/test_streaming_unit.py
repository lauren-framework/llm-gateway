"""Unit tests: SSE parsing, stream relay and serializer selection."""
from __future__ import annotations

import asyncio

import httpx

from llm_gateway.core.metrics import MetricsManager
from llm_gateway.core.streaming import SSEFrame, SSEParser, StreamManager
from llm_gateway.models.canonical import CanonicalUsage
from llm_gateway.protocols.anthropic import AnthropicStreamSerializer
from llm_gateway.protocols.openai import OpenAIStreamSerializer


class TestSSEParser:
    def test_single_frame(self) -> None:
        parser = SSEParser()
        frames = parser.feed(b"event: message_start\ndata: {\"a\": 1}\n\n")
        assert frames == [SSEFrame(event="message_start", data='{"a": 1}')]

    def test_split_across_chunks(self) -> None:
        parser = SSEParser()
        assert parser.feed(b'event: ping\ndata: {"x"') == []
        frames = parser.feed(b': 1}\n\nda')
        assert frames == [SSEFrame(event="ping", data='{"x": 1}')]

    def test_crlf_terminators(self) -> None:
        parser = SSEParser()
        frames = parser.feed(b"event: a\r\ndata: 1\r\n\r\n")
        assert frames == [SSEFrame(event="a", data="1")]

    def test_multi_line_data_joined_with_newline(self) -> None:
        parser = SSEParser()
        frames = parser.feed(b"data: line1\ndata: line2\n\n")
        assert frames == [SSEFrame(event=None, data="line1\nline2")]

    def test_comments_produce_comment_frames(self) -> None:
        parser = SSEParser()
        frames = parser.feed(b": keep-alive\n\n")
        assert frames == [SSEFrame(event=None, data="", comment="keep-alive")]

    def test_openai_data_only(self) -> None:
        parser = SSEParser()
        frames = parser.feed(b'data: {"k": 1}\n\ndata: [DONE]\n\n')
        assert frames[0].event is None
        assert frames[1].data == "[DONE]"

    def test_multiple_frames_one_chunk(self) -> None:
        parser = SSEParser()
        frames = parser.feed(b"data: 1\n\ndata: 2\n\ndata: 3\n\n")
        assert [f.data for f in frames] == ["1", "2", "3"]

    def test_str_input(self) -> None:
        parser = SSEParser()
        assert parser.feed("data: x\n\n") == [SSEFrame(event=None, data="x")]

    def test_id_and_retry_fields_ignored(self) -> None:
        parser = SSEParser()
        frames = parser.feed(b"id: 42\nretry: 100\ndata: x\n\n")
        assert frames == [SSEFrame(event=None, data="x")]


def _run(coro):
    return asyncio.run(coro)


class FakeUpstream:
    """Duck-typed stand-in for an httpx streaming response."""

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks
        self.headers = httpx.Headers({"content-type": "text/event-stream"})
        self.closed = False

    async def aiter_bytes(self):
        for chunk in self._chunks:
            yield chunk

    async def aclose(self):
        self.closed = True


class TestRelay:
    def _upstream(self, chunks: list[bytes]) -> FakeUpstream:
        return FakeUpstream(chunks)

    def test_anthropic_to_anthropic(self) -> None:
        manager = StreamManager(MetricsManager())
        chunks = [
            b'event: message_start\ndata: {"type":"message_start","message":{"id":"m1","model":"up","usage":{"input_tokens":5}}}\n\n',
            b'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Hi"}}\n\n',
            b'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":2}}\n\n',
            b'event: message_stop\ndata: {"type":"message_stop"}\n\n',
        ]
        serializer = AnthropicStreamSerializer(model_alias="alias")
        usage_seen = []
        text = b"".join(
            _run(
                _collect(
                    manager.relay(
                        self._upstream(chunks),
                        source_protocol="anthropic",
                        target_serializer=serializer,
                        model_alias="alias",
                        on_usage=usage_seen.append,
                    )
                )
            )
        ).decode()
        assert "message_start" in text
        assert '"model":"alias"' in text
        assert "message_stop" in text
        assert usage_seen == [CanonicalUsage(input_tokens=5, output_tokens=2)]

    def test_openai_to_anthropic_cross_protocol(self) -> None:
        manager = StreamManager(MetricsManager())
        chunks = [
            b'data: {"id":"c1","choices":[{"index":0,"delta":{"role":"assistant","content":""},"finish_reason":null}]}\n\n',
            b'data: {"id":"c1","choices":[{"index":0,"delta":{"content":"Hello"},"finish_reason":null}]}\n\n',
            b'data: {"id":"c1","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n',
            b"data: [DONE]\n\n",
        ]
        serializer = AnthropicStreamSerializer(model_alias="alias")
        text = b"".join(
            _run(
                _collect(
                    manager.relay(
                        self._upstream(chunks), source_protocol="openai", target_serializer=serializer, model_alias="alias"
                    )
                )
            )
        ).decode()
        assert "event: message_start" in text
        assert "event: content_block_start" in text
        assert "Hello" in text
        assert "event: message_stop" in text

    def test_anthropic_to_openai_cross_protocol(self) -> None:
        manager = StreamManager(MetricsManager())
        chunks = [
            b'event: message_start\ndata: {"type":"message_start","message":{"id":"m","model":"up","usage":{"input_tokens":3}}}\n\n',
            b'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Yo"}}\n\n',
            b'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":1}}\n\n',
            b'event: message_stop\ndata: {"type":"message_stop"}\n\n',
        ]
        serializer = OpenAIStreamSerializer(model_alias="alias")
        text = b"".join(
            _run(
                _collect(
                    manager.relay(
                        self._upstream(chunks), source_protocol="anthropic", target_serializer=serializer, model_alias="alias"
                    )
                )
            )
        ).decode()
        assert "chat.completion.chunk" in text
        assert '"content":"Yo"' in text
        assert '"finish_reason":"stop"' in text
        assert "data: [DONE]" in text

    def test_malformed_json_frames_skipped(self) -> None:
        manager = StreamManager(MetricsManager())
        chunks = [
            b"data: {broken\n\n",
            b'data: {"id":"c","choices":[{"index":0,"delta":{"content":"ok"},"finish_reason":null}]}\n\n',
            b"data: [DONE]\n\n",
        ]
        serializer = OpenAIStreamSerializer(model_alias="a")
        text = b"".join(
            _run(
                _collect(
                    manager.relay(
                        self._upstream(chunks), source_protocol="openai", target_serializer=serializer, model_alias="a"
                    )
                )
            )
        ).decode()
        assert '"content":"ok"' in text

    def test_error_chunk_translated(self) -> None:
        manager = StreamManager(MetricsManager())
        chunks = [
            b'data: {"error": {"message": "overloaded", "type": "server_error"}}\n\n',
            b"data: [DONE]\n\n",
        ]
        serializer = OpenAIStreamSerializer(model_alias="a")
        text = b"".join(
            _run(
                _collect(
                    manager.relay(
                        self._upstream(chunks), source_protocol="openai", target_serializer=serializer, model_alias="a"
                    )
                )
            )
        ).decode()
        assert '"error"' in text
        assert "data: [DONE]" in text

    def test_upstream_http_error_mid_stream(self) -> None:
        manager = StreamManager(MetricsManager())

        async def broken_chunks():
            yield b'data: {"id":"c","choices":[{"index":0,"delta":{"content":"par"}}]}\n\n'
            raise httpx.ReadError("connection reset")

        class BrokenUpstream:
            headers = httpx.Headers({})

            def aiter_bytes(self):
                return broken_chunks()

            async def aclose(self):
                return None

        serializer = OpenAIStreamSerializer(model_alias="a")
        text = b"".join(
            _run(
                _collect(
                    manager.relay(
                        BrokenUpstream(), source_protocol="openai", target_serializer=serializer, model_alias="a"
                    )
                )
            )
        ).decode()
        assert '"error"' in text

    def test_passthrough_headers_selection(self) -> None:
        headers = httpx.Headers(
            {
                "request-id": "req-1",
                "anthropic-ratelimit-requests-remaining": "9",
                "content-type": "text/event-stream",
                "x-secret": "nope",
            }
        )
        forwarded = StreamManager.passthrough_headers(headers)
        assert forwarded == {
            "request-id": "req-1",
            "anthropic-ratelimit-requests-remaining": "9",
        }

    def test_make_serializer_variants(self) -> None:
        assert isinstance(StreamManager.make_serializer("anthropic", "a", False), AnthropicStreamSerializer)
        assert isinstance(StreamManager.make_serializer("openai", "a", False), OpenAIStreamSerializer)
        from llm_gateway.protocols.openai import CompletionsStreamSerializer

        assert isinstance(
            StreamManager.make_serializer("openai", "a", False, shape="completions"), CompletionsStreamSerializer
        )


async def _collect(aiter):
    out = []
    async for chunk in aiter:
        out.append(chunk)
    return out
