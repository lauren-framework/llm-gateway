"""Streaming plumbing: SSE parsing, canonical relay, and stream management.

The gateway never buffers a whole upstream response. Bytes flow:

    upstream httpx stream
      -> :class:`SSEParser` (incremental, boundary-safe)
      -> source-protocol frame parser (Anthropic or OpenAI)
      -> canonical stream events
      -> target-protocol serializer
      -> bytes yielded to the client through Lauren's raw ``Response.stream``

Event ordering and SSE boundaries are preserved; the relay adds no
re-serialization beyond the target protocol framing. Client disconnects
cancel the relay generator (Lauren cancels ``Response.stream`` producers),
whose ``finally`` closes the upstream response and therefore cancels the
upstream request.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import httpx

from llm_gateway.core.metrics import MetricsManager
from llm_gateway.exceptions import GatewayError, ProviderError
from llm_gateway.models.canonical import (
    Stop,
    StreamError,
    StreamStart,
    TextDelta,
    ToolCallStart,
)
from llm_gateway.protocols.anthropic import parse_stream_frame as parse_anthropic_frame
from llm_gateway.protocols.anthropic import stream_end_state as anthropic_end_state
from llm_gateway.protocols.openai import parse_stream_frame as parse_openai_frame
from llm_gateway.protocols.openai import stream_end_state as openai_end_state

__all__ = ["SSEFrame", "SSEParser", "StreamManager"]

_PASSTHROUGH_HEADER_PREFIXES = (
    "request-id",
    "x-request-id",
    "anthropic-request-id",
    "anthropic-ratelimit-",
    "openai-",
    "ratelimit-",
    "x-ratelimit-",
)


@dataclass(frozen=True)
class SSEFrame:
    """One parsed SSE frame.

    Attributes:
        event: The ``event:`` field, or ``None`` when absent.
        data: The joined ``data:`` payload (may be empty).
        comment: Leading comment text (``: keep-alive``), when the block is a comment.
    """

    event: str | None
    data: str
    comment: str | None = None


class SSEParser:
    """Incremental, boundary-safe Server-Sent Events parser.

    Feed raw bytes (any chunk size); completed frames are returned as they
    become available. Handles ``\r\n`` and ``\n`` line endings, multi-line
    ``data:`` fields, ``event:``/``id:`` fields and comment lines.
    """

    def __init__(self) -> None:
        self._buffer = ""

    def feed(self, chunk: bytes | str) -> list[SSEFrame]:
        """Consume ``chunk`` and return all frames completed by it."""
        if isinstance(chunk, bytes):
            chunk = chunk.decode("utf-8", errors="replace")
        self._buffer += chunk
        frames: list[SSEFrame] = []
        while True:
            index = self._find_terminator()
            if index is None:
                break
            block = self._buffer[: index[0]]
            self._buffer = self._buffer[index[1] :]
            frame = self._parse_block(block)
            if frame is not None:
                frames.append(frame)
        return frames

    def _find_terminator(self) -> tuple[int, int] | None:
        for terminator in ("\r\n\r\n", "\n\n", "\r\r"):
            index = self._buffer.find(terminator)
            if index != -1:
                return index, index + len(terminator)
        return None

    @staticmethod
    def _parse_block(block: str) -> SSEFrame | None:
        data_lines: list[str] = []
        event: str | None = None
        comment: str | None = None
        only_comments = True
        for line in block.splitlines():
            if not line or line.startswith(":"):
                if line.startswith(":") and comment is None:
                    comment = line[1:].lstrip()
                continue
            only_comments = False
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip(" ") if line[5:6] == " " else line[5:])
            elif line.startswith("event:"):
                event = line[6:].lstrip(" ")
            elif line.startswith("id:") or line.startswith("retry:"):
                continue
            elif ":" in line:
                field, _, value = line.partition(":")
                if field == "data":
                    data_lines.append(value.lstrip(" "))
        if only_comments:
            return SSEFrame(event=None, data="", comment=comment)
        return SSEFrame(event=event, data="\n".join(data_lines))


class StreamManager:
    """Relays upstream SSE streams to clients with metrics and cancellation.

    One manager instance serves the whole application; all mutable state is
    metrics counters, so concurrent streams are independent.
    """

    def __init__(self, metrics: MetricsManager) -> None:  # noqa: ANN001
        self._metrics = metrics

    # --- helpers -----------------------------------------------------------------

    @staticmethod
    def passthrough_headers(headers: httpx.Headers) -> dict[str, str]:
        """Select upstream response headers worth forwarding to the client."""
        forwarded: dict[str, str] = {}
        for name, value in headers.items():
            lowered = name.lower()
            if lowered.startswith(_PASSTHROUGH_HEADER_PREFIXES):
                forwarded[name] = value
        return forwarded

    @staticmethod
    def make_serializer(target_protocol: str, model_alias: str, include_usage: bool, shape: str = "chat"):
        """Create the target-protocol stream serializer.

        Args:
            target_protocol: ``"anthropic"`` or ``"openai"``.
            model_alias: Alias advertised in serialized frames.
            include_usage: Whether to emit a final usage chunk (OpenAI).
            shape: ``"chat"`` or ``"completions"`` for the OpenAI protocol.
        """
        from llm_gateway.protocols.anthropic import AnthropicStreamSerializer
        from llm_gateway.protocols.openai import CompletionsStreamSerializer, OpenAIStreamSerializer

        if target_protocol == "anthropic":
            return AnthropicStreamSerializer(model_alias=model_alias)
        if shape == "completions":
            return CompletionsStreamSerializer(model_alias=model_alias, include_usage=include_usage)
        return OpenAIStreamSerializer(model_alias=model_alias, include_usage=include_usage)

    # --- relay ---------------------------------------------------------------------

    async def relay(
        self,
        upstream: httpx.Response,
        *,
        source_protocol: str,
        target_serializer,
        model_alias: str,
        include_usage: bool = False,
        on_usage: Callable[[Any], None] | None = None,
        on_first_token: Callable[[], None] | None = None,
    ) -> AsyncIterator[bytes]:
        """Yield client-facing SSE bytes from a streaming upstream response.

        The upstream response is closed in ``finally`` — whether the stream
        completes, the client disconnects (generator cancelled), or the
        upstream dies mid-stream.
        """
        self._metrics.stream_started()
        parser = SSEParser()
        state: dict[str, Any] = {}
        first_token_seen = False
        usage_recorded = False
        try:
            async for chunk in upstream.aiter_bytes():
                for frame in parser.feed(chunk):
                    events, done = self._translate_frame(frame, source_protocol, state, include_usage)
                    if events and not first_token_seen and self._is_content(events):
                        first_token_seen = True
                        if on_first_token is not None:
                            on_first_token()
                    if on_usage is not None:
                        for event in events:
                            if isinstance(event, Stop):
                                on_usage(event.usage)
                                usage_recorded = True
                    for event in events:
                        for text in target_serializer.handle(event):
                            yield text.encode("utf-8")
                    if done:
                        return
            for event in self._end_of_stream(source_protocol, state):
                if on_usage is not None and isinstance(event, Stop):
                    on_usage(event.usage)
                    usage_recorded = True
                for text in target_serializer.handle(event):
                    yield text.encode("utf-8")
        except asyncio.CancelledError:
            # Client disconnected: Lauren cancelled this generator. Close the
            # upstream so the provider stops generating.
            raise
        except httpx.HTTPError as exc:
            error = ProviderError(
                f"upstream stream interrupted: {type(exc).__name__}",
                upstream_status=502,
                provider=None,
            )
            for text in target_serializer.handle(StreamError(error=error)):
                yield text.encode("utf-8")
        except GatewayError as exc:
            for text in target_serializer.handle(StreamError(error=exc)):
                yield text.encode("utf-8")
        finally:
            with contextlib.suppress(Exception):
                await upstream.aclose()
            if not usage_recorded and on_usage is not None and state.get("usage"):
                on_usage(state["usage"])
            self._metrics.stream_finished()

    # --- frame translation ---------------------------------------------------------

    def _translate_frame(
        self,
        frame: SSEFrame,
        source_protocol: str,
        state: dict[str, Any],
        include_usage: bool,
    ) -> tuple[list[Any], bool]:
        """Translate one parsed SSE frame; returns ``(events, stream_done)``."""
        if source_protocol == "anthropic":
            if frame.comment is not None and not frame.data:
                return [], False
            if frame.data:
                try:
                    data = json.loads(frame.data)
                except ValueError:
                    return [], False
                events = parse_anthropic_frame(frame.event, data, state)
                return events, False
            return [], False
        # OpenAI flavor: data-only frames with a [DONE] sentinel.
        if frame.data == "[DONE]":
            events = openai_end_state(state)
            return events, True
        if not frame.data:
            return [], False
        try:
            data = json.loads(frame.data)
        except ValueError:
            return [], False
        if isinstance(data, dict) and "error" in data and "choices" not in data:
            error_payload = data["error"]
            message = (
                error_payload.get("message", "upstream stream error")
                if isinstance(error_payload, dict)
                else str(error_payload)
            )
            from llm_gateway.models.canonical import StreamError as _StreamError

            return [_StreamError(error=ProviderError(str(message), upstream_status=502))], False
        return parse_openai_frame(data, state), False

    @staticmethod
    def _end_of_stream(source_protocol: str, state: dict[str, Any]) -> list[Any]:
        if source_protocol == "anthropic":
            return anthropic_end_state(state)
        return openai_end_state(state)

    @staticmethod
    def _is_content(events: list[Any]) -> bool:
        return any(isinstance(event, (TextDelta, ToolCallStart, StreamStart)) for event in events)
