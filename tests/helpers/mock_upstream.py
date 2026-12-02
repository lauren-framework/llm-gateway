"""Mock upstream LLM servers for integration and streaming tests.

A small hand-written ASGI application served by uvicorn on an ephemeral
local port. No external API credentials are ever required. Supports:

* Anthropic ``/v1/messages`` (non-streaming and SSE) and
  ``/v1/messages/count_tokens``,
* OpenAI ``/chat/completions`` and ``/embeddings``,
* scripted failures (status codes, malformed bodies),
* slow chunked streaming,
* detection of client disconnects (upstream cancellation checks).
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable
from typing import Any

import uvicorn

__all__ = ["MockUpstream", "MockUpstreamServer"]


def _default_anthropic_stream(payload: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    return [
        (
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": "msg_stream",
                    "type": "message",
                    "role": "assistant",
                    "model": payload.get("model", "upstream"),
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": {"input_tokens": 13, "output_tokens": 0},
                },
            },
        ),
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "stream"}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ing"}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": 4},
            },
        ),
        ("message_stop", {"type": "message_stop"}),
    ]


def _default_openai_stream() -> list[dict[str, Any] | str]:
    return [
        {
            "id": "chatcmpl-stream",
            "object": "chat.completion.chunk",
            "model": "upstream",
            "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}],
        },
        {
            "id": "chatcmpl-stream",
            "object": "chat.completion.chunk",
            "model": "upstream",
            "choices": [{"index": 0, "delta": {"content": "stream"}, "finish_reason": None}],
        },
        {
            "id": "chatcmpl-stream",
            "object": "chat.completion.chunk",
            "model": "upstream",
            "choices": [{"index": 0, "delta": {"content": "ing"}, "finish_reason": None}],
        },
        {
            "id": "chatcmpl-stream",
            "object": "chat.completion.chunk",
            "model": "upstream",
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        },
        {
            "id": "chatcmpl-stream",
            "object": "chat.completion.chunk",
            "model": "upstream",
            "choices": [],
            "usage": {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11},
        },
        "[DONE]",
    ]


class MockUpstream:
    """ASGI app emulating Anthropic/OpenAI upstreams with scripted behaviour."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.client_disconnects: list[str] = []
        self.stream_starts: list[str] = []
        self.stream_completions: list[str] = []
        self.anthropic_response: dict[str, Any] | None = None
        self.anthropic_error: tuple[int, dict[str, Any]] | None = None
        self.anthropic_stream_events: list[tuple[str, dict[str, Any]]] | None = None
        self.openai_response: dict[str, Any] | None = None
        self.openai_error: tuple[int, dict[str, Any]] | None = None
        self.openai_stream_chunks: list[dict[str, Any] | str] | None = None
        self.chunk_delay: float = 0.0
        self.count_tokens_response: int = 42
        self.embeddings_response: dict[str, Any] | None = None
        self.raw_response: tuple[int, bytes] | None = None
        self.refuse_connections: bool = False
        self.fail_next_openai: int = 0
        self.fail_next_anthropic: int = 0

    def reset(self) -> None:
        self.requests.clear()
        self.client_disconnects.clear()
        self.stream_starts.clear()
        self.stream_completions.clear()

    # --- ASGI ---------------------------------------------------------------------

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        assert scope["type"] == "http"
        if self.refuse_connections:
            await send({"type": "http.response.start", "status": 503, "headers": []})
            await send({"type": "http.response.body", "body": b"overloaded", "more_body": False})
            return

        body = b""
        while True:
            message = await receive()
            if message["type"] == "http.request":
                body += message.get("body", b"")
                if not message.get("more_body"):
                    break
            elif message["type"] == "http.disconnect":  # pragma: no cover - pre-body disconnect
                return

        path = scope["path"]
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        self.requests.append({"path": path, "headers": headers, "body": body})

        if path.endswith("/v1/messages") and self._wants_stream(body) and self.anthropic_error is None:
            await self._stream_anthropic(body, receive, send)
            return
        if path.endswith("/chat/completions") and self._wants_stream(body) and self.openai_error is None:
            await self._stream_openai(body, receive, send)
            return

        status, resp_headers, payload = self._route(path, body)
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [(k.lower().encode(), v.encode()) for k, v in resp_headers.items()],
            }
        )
        await send({"type": "http.response.body", "body": payload, "more_body": False})

    @staticmethod
    def _wants_stream(body: bytes) -> bool:
        try:
            return bool(json.loads(body or b"{}").get("stream"))
        except ValueError:
            return False

    # --- routing --------------------------------------------------------------------

    def _route(self, path: str, body: bytes):
        if self.raw_response is not None:
            status, raw = self.raw_response
            return status, {"content-type": "application/json"}, raw
        if path.endswith("/v1/messages/count_tokens"):
            return 200, {"content-type": "application/json"}, json.dumps(
                {"input_tokens": self.count_tokens_response}
            ).encode()
        if path.endswith("/v1/messages"):
            return self._messages(body)
        if path.endswith("/chat/completions"):
            return self._chat(body)
        if path.endswith("/embeddings"):
            if self.embeddings_response is not None:
                return 200, {"content-type": "application/json"}, json.dumps(self.embeddings_response).encode()
            return 200, {"content-type": "application/json"}, json.dumps(
                {
                    "object": "list",
                    "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2, 0.3]}],
                    "model": "upstream-embed",
                    "usage": {"prompt_tokens": 3, "total_tokens": 3},
                }
            ).encode()
        return 404, {"content-type": "application/json"}, json.dumps(
            {"error": {"message": "unknown path", "type": "not_found_error"}}
        ).encode()

    # --- anthropic ---------------------------------------------------------------------

    def _messages(self, body: bytes):
        if self.fail_next_anthropic > 0:
            self.fail_next_anthropic -= 1
            return 500, {"content-type": "application/json"}, json.dumps(
                {"type": "error", "error": {"type": "api_error", "message": "injected failure"}}
            ).encode()
        if self.anthropic_error is not None:
            status, error = self.anthropic_error
            return status, {"content-type": "application/json"}, json.dumps(error).encode()
        payload = json.loads(body) if body else {}
        response = self.anthropic_response or {
            "id": "msg_upstream",
            "type": "message",
            "role": "assistant",
            "model": payload.get("model", "upstream"),
            "content": [{"type": "text", "text": "Hello from upstream"}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 11, "output_tokens": 7},
        }
        return 200, {"content-type": "application/json", "request-id": "req-upstream-1"}, json.dumps(response).encode()

    # --- openai ----------------------------------------------------------------------

    def _chat(self, body: bytes):
        if self.fail_next_openai > 0:
            self.fail_next_openai -= 1
            return 500, {"content-type": "application/json"}, json.dumps(
                {"error": {"message": "injected failure", "type": "server_error"}}
            ).encode()
        if self.openai_error is not None:
            status, error = self.openai_error
            return status, {"content-type": "application/json"}, json.dumps(error).encode()
        payload = json.loads(body) if body else {}
        response = self.openai_response or {
            "id": "chatcmpl-upstream",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": payload.get("model", "upstream"),
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "Hello from upstream"},
                    "logprobs": None,
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 9, "completion_tokens": 5, "total_tokens": 14},
        }
        return 200, {"content-type": "application/json"}, json.dumps(response).encode()

    # --- streaming ----------------------------------------------------------------------

    async def _stream_anthropic(self, body: bytes, receive: Callable, send: Callable) -> None:
        payload = json.loads(body) if body else {}
        self.stream_starts.append("/v1/messages")
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"text/event-stream"),
                    (b"request-id", b"req-stream-1"),
                ],
            }
        )
        await self._send_events(
            receive,
            send,
            (
                f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"
                for event, data in (self.anthropic_stream_events or _default_anthropic_stream(payload))
            ),
        )

    async def _stream_openai(self, body: bytes, receive: Callable, send: Callable) -> None:
        self.stream_starts.append("/chat/completions")
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/event-stream")],
            }
        )
        chunks = self.openai_stream_chunks or _default_openai_stream()

        def frames() -> list[str]:
            out = []
            for chunk in chunks:
                if chunk == "__ABORT__":
                    out.append("__ABORT__")
                elif chunk == "[DONE]":
                    out.append("data: [DONE]\n\n")
                else:
                    out.append(f"data: {json.dumps(chunk, separators=(',', ':'))}\n\n")
            return out

        await self._send_events(receive, send, frames())

    async def _send_events(self, receive: Callable, send: Callable, frames) -> None:
        disconnected = asyncio.Event()
        watcher = asyncio.create_task(self._watch_disconnect(receive, disconnected))
        completed = False
        try:
            for frame in frames:
                if frame == "__ABORT__":
                    # Simulate an upstream crash: stop sending mid-stream. The
                    # ASGI server closes the connection with the body unfinished.
                    return
                await send({"type": "http.response.body", "body": frame.encode(), "more_body": True})
                if self.chunk_delay:
                    await asyncio.sleep(self.chunk_delay)
            await send({"type": "http.response.body", "body": b"", "more_body": False})
            completed = True
        except asyncio.CancelledError:
            self.client_disconnects.append("stream")
            raise
        finally:
            watcher.cancel()
            if completed:
                self.stream_completions.append("stream")

    async def _watch_disconnect(self, receive: Callable, disconnected: asyncio.Event) -> None:
        """Read ``receive()`` until the client disconnects, then raise into the sender."""
        try:
            while True:
                message = await receive()
                if message.get("type") == "http.disconnect":
                    self.client_disconnects.append("stream")
                    disconnected.set()
                    raise ConnectionError("client disconnected")
        except asyncio.CancelledError:
            raise


class MockUpstreamServer:
    """Runs a :class:`MockUpstream` on an ephemeral port in a background thread."""

    def __init__(self, upstream: MockUpstream | None = None) -> None:
        self.upstream = upstream or MockUpstream()
        config = uvicorn.Config(
            self.upstream,
            host="127.0.0.1",
            port=0,
            log_level="error",
            lifespan="off",
        )
        self.server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self.server.run, daemon=True)

    @property
    def base_url(self) -> str:
        sockets = self.server.servers[0].sockets
        host, port = sockets[0].getsockname()[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> MockUpstreamServer:
        self._thread.start()
        for _ in range(250):
            if self.server.started:
                return self
            time.sleep(0.02)
        raise RuntimeError("mock upstream failed to start")

    def __exit__(self, *exc) -> None:
        self.server.should_exit = True
        self._thread.join(timeout=5)
