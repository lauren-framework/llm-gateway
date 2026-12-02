"""Anthropic Messages API protocol transformers.

Covers:

* parsing client requests (``POST /v1/messages``) into the canonical model,
* serializing canonical responses back to the Anthropic wire format,
* streaming: parsing Anthropic SSE frames into canonical events and
  serializing canonical events into Anthropic SSE frames,
* the ``/v1/messages/count_tokens`` payload shape.

Anthropic SSE event sequence (emitted by :class:`AnthropicStreamSerializer`):

``message_start`` -> ``content_block_start`` -> ``content_block_delta``* ->
``content_block_stop`` -> ``ping``* -> ``message_delta`` -> ``message_stop``,
with ``error`` events for mid-stream failures.
"""
from __future__ import annotations

import json
from typing import Any

from llm_gateway.exceptions import InvalidRequestError, ProviderError
from llm_gateway.models.canonical import (
    BlockClose,
    CanonicalBlock,
    CanonicalMessage,
    CanonicalParams,
    CanonicalRequest,
    CanonicalResponse,
    CanonicalTool,
    CanonicalUsage,
    ImageBlock,
    Ping,
    Role,
    Stop,
    StopReason,
    StreamError,
    StreamStart,
    TextBlock,
    TextDelta,
    ThinkingConfig,
    ToolCallArgsDelta,
    ToolCallBlock,
    ToolCallStart,
    ToolChoice,
    ToolResultBlock,
)

__all__ = [
    "AnthropicStreamSerializer",
    "build_upstream_payload",
    "parse_count_tokens_request",
    "parse_stream_frame",
    "parse_chat_request",
    "serialize_chat_response",
    "stream_end_state",
]

ANTHROPIC_VERSION = "2023-06-01"


def _parse_blocks(raw: Any, *, where: str) -> tuple[CanonicalBlock, ...]:
    """Parse a message ``content`` value (string or block list)."""
    if isinstance(raw, str):
        return (TextBlock(raw),)
    if not isinstance(raw, list):
        raise InvalidRequestError(f"{where}: content must be a string or a list of blocks")
    blocks: list[CanonicalBlock] = []
    for i, item in enumerate(raw):
        if isinstance(item, str):
            blocks.append(TextBlock(item))
            continue
        if not isinstance(item, dict):
            raise InvalidRequestError(f"{where}.content[{i}]: block must be an object")
        block_type = item.get("type")
        if block_type == "text":
            blocks.append(TextBlock(str(item.get("text", ""))))
        elif block_type == "image":
            source = item.get("source") or {}
            if source.get("type") != "base64":
                raise InvalidRequestError(
                    f"{where}.content[{i}]: only base64 image sources are supported"
                )
            blocks.append(
                ImageBlock(
                    media_type=str(source.get("media_type", "image/png")),
                    data=str(source.get("data", "")),
                )
            )
        elif block_type == "tool_use":
            blocks.append(
                ToolCallBlock(
                    id=str(item.get("id", "")),
                    name=str(item.get("name", "")),
                    arguments=item.get("input") or {},
                )
            )
        elif block_type == "tool_result":
            content = item.get("content")
            if isinstance(content, list):
                text_parts = []
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "text":
                        text_parts.append(str(part.get("text", "")))
                    elif isinstance(part, str):
                        text_parts.append(part)
                joined = "".join(text_parts)
            else:
                joined = "" if content is None else str(content)
            blocks.append(
                ToolResultBlock(
                    call_id=str(item.get("tool_use_id", "")),
                    content=joined,
                    is_error=bool(item.get("is_error", False)),
                )
            )
        elif block_type in ("thinking", "redacted_thinking", "document"):
            continue  # provider-specific blocks are dropped at the gateway edge
        else:
            raise InvalidRequestError(f"{where}.content[{i}]: unsupported block type '{block_type}'")
    return tuple(blocks)


def parse_chat_request(payload: dict[str, Any]) -> tuple[str, CanonicalRequest]:
    """Parse an Anthropic Messages API request into canonical form.

    Args:
        payload: The decoded request JSON.

    Returns:
        ``(model_alias, canonical_request)``.

    Raises:
        InvalidRequestError: If required fields are missing or malformed.
    """
    if not isinstance(payload, dict):
        raise InvalidRequestError("request body must be a JSON object")
    alias = payload.get("model")
    if not alias or not isinstance(alias, str):
        raise InvalidRequestError("'model' is required and must be a string")
    raw_messages = payload.get("messages")
    if not isinstance(raw_messages, list) or not raw_messages:
        raise InvalidRequestError("'messages' must be a non-empty list")

    system_parts: list[str] = []
    raw_system = payload.get("system")
    if isinstance(raw_system, str):
        system_parts.append(raw_system)
    elif isinstance(raw_system, list):
        for block in raw_system:
            if isinstance(block, dict) and block.get("type") == "text":
                system_parts.append(str(block.get("text", "")))
            elif isinstance(block, str):
                system_parts.append(block)
    system = "\n".join(p for p in system_parts if p)

    messages: list[CanonicalMessage] = []
    for i, item in enumerate(raw_messages):
        if not isinstance(item, dict):
            raise InvalidRequestError(f"messages[{i}] must be an object")
        role_raw = item.get("role")
        if role_raw not in ("user", "assistant"):
            raise InvalidRequestError(f"messages[{i}].role must be 'user' or 'assistant', got '{role_raw}'")
        messages.append(
            CanonicalMessage(
                role=Role(role_raw),
                content=_parse_blocks(item.get("content"), where=f"messages[{i}]"),
            )
        )

    tools: list[CanonicalTool] = []
    raw_tools = payload.get("tools")
    if isinstance(raw_tools, list):
        for i, tool in enumerate(raw_tools):
            if not isinstance(tool, dict):
                raise InvalidRequestError(f"tools[{i}] must be an object")
            name = tool.get("name")
            if not name:
                raise InvalidRequestError(f"tools[{i}].name is required")
            tools.append(
                CanonicalTool(
                    name=str(name),
                    description=str(tool.get("description", "")),
                    parameters=tool.get("input_schema") or {},
                )
            )

    tool_choice: ToolChoice | None = None
    raw_choice = payload.get("tool_choice")
    if isinstance(raw_choice, dict):
        mode = raw_choice.get("type", "auto")
        tool_choice = ToolChoice(mode=str(mode), name=raw_choice.get("name"))

    thinking: ThinkingConfig | None = None
    raw_thinking = payload.get("thinking")
    if isinstance(raw_thinking, dict) and raw_thinking.get("type") == "enabled":
        thinking = ThinkingConfig(budget_tokens=int(raw_thinking.get("budget_tokens", 1024)))

    known = {
        "model", "messages", "system", "max_tokens", "temperature", "top_p", "top_k",
        "stop_sequences", "stream", "tools", "tool_choice", "thinking", "metadata",
    }
    extra = {k: v for k, v in payload.items() if k not in known and k != "stream_options"}

    params = CanonicalParams(
        max_tokens=payload.get("max_tokens"),
        temperature=payload.get("temperature"),
        top_p=payload.get("top_p"),
        top_k=payload.get("top_k"),
        stop_sequences=tuple(payload.get("stop_sequences") or ()),
        stream=bool(payload.get("stream", False)),
        tool_choice=tool_choice,
        thinking=thinking,
        metadata=payload.get("metadata") or {},
        extra=extra,
    )
    return alias, CanonicalRequest(
        model=alias,
        system=system,
        messages=tuple(messages),
        tools=tuple(tools),
        params=params,
        metadata=params.metadata,
    )


def build_upstream_payload(request: CanonicalRequest) -> dict[str, Any]:
    """Build the Anthropic Messages API payload for an upstream call."""
    messages: list[dict[str, Any]] = []
    for message in request.messages:
        blocks: list[dict[str, Any]] = []
        for block in message.content:
            if isinstance(block, TextBlock):
                blocks.append({"type": "text", "text": block.text})
            elif isinstance(block, ImageBlock):
                blocks.append(
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": block.media_type, "data": block.data},
                    }
                )
            elif isinstance(block, ToolCallBlock):
                blocks.append(
                    {"type": "tool_use", "id": block.id, "name": block.name, "input": block.arguments}
                )
            elif isinstance(block, ToolResultBlock):
                blocks.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.call_id,
                        "content": block.content,
                        "is_error": block.is_error,
                    }
                )
        messages.append({"role": message.role.value, "content": blocks or [{"type": "text", "text": ""}]})

    payload: dict[str, Any] = {"model": request.model, "messages": messages}
    if request.system:
        payload["system"] = request.system
    params = request.params
    payload["max_tokens"] = params.max_tokens if params.max_tokens is not None else 4096
    if params.temperature is not None:
        payload["temperature"] = params.temperature
    if params.top_p is not None:
        payload["top_p"] = params.top_p
    if params.top_k is not None:
        payload["top_k"] = params.top_k
    if params.stop_sequences:
        payload["stop_sequences"] = list(params.stop_sequences)
    if params.stream:
        payload["stream"] = True
    if params.thinking is not None:
        payload["thinking"] = {"type": "enabled", "budget_tokens": params.thinking.budget_tokens}
    if request.tools:
        payload["tools"] = [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.parameters or {"type": "object", "properties": {}},
            }
            for tool in request.tools
        ]
        if params.tool_choice is not None:
            choice: dict[str, Any] = {"type": params.tool_choice.mode}
            if params.tool_choice.name:
                choice["name"] = params.tool_choice.name
            payload["tool_choice"] = choice
    if params.metadata:
        payload["metadata"] = params.metadata
    return payload


def serialize_chat_response(response: CanonicalResponse, *, model_alias: str) -> dict[str, Any]:
    """Serialize a canonical response to the Anthropic message shape."""
    content: list[dict[str, Any]] = []
    for block in response.content:
        if isinstance(block, TextBlock):
            content.append({"type": "text", "text": block.text})
        elif isinstance(block, ToolCallBlock):
            content.append(
                {"type": "tool_use", "id": block.id, "name": block.name, "input": block.arguments}
            )
    return {
        "id": response.id or "msg_gateway",
        "type": "message",
        "role": "assistant",
        "model": model_alias,
        "content": content,
        "stop_reason": response.stop_reason.for_anthropic(),
        "stop_sequence": None,
        "usage": {
            "input_tokens": response.usage.input_tokens,
            "output_tokens": response.usage.output_tokens,
            "cache_read_input_tokens": response.usage.cache_read_tokens,
            "cache_creation_input_tokens": response.usage.cache_creation_tokens,
        },
    }


def parse_stream_frame(event: str | None, data: dict[str, Any], state: dict[str, Any]) -> list:
    """Parse one Anthropic SSE frame into canonical stream events.

    Args:
        event: The SSE ``event:`` name (``None`` for untyped frames).
        data: The decoded ``data:`` JSON payload.
        state: Per-stream parser state (captures usage and stop reason).

    Returns:
        Zero or more canonical stream events.
    """
    if not isinstance(data, dict):
        return []
    kind = event or data.get("type")
    events: list[Any] = []
    if kind == "message_start":
        message = data.get("message") or {}
        usage = (message.get("usage") or {}) if isinstance(message.get("usage"), dict) else {}
        state["input_tokens"] = int(usage.get("input_tokens") or 0)
        state["cache_read"] = int(usage.get("cache_read_input_tokens") or 0)
        state["cache_creation"] = int(usage.get("cache_creation_input_tokens") or 0)
        events.append(
            StreamStart(
                message_id=str(message.get("id", "msg_gateway")),
                model=str(message.get("model", "")),
                input_tokens=state["input_tokens"],
            )
        )
    elif kind == "content_block_start":
        block = data.get("content_block") or {}
        if block.get("type") == "tool_use":
            events.append(
                ToolCallStart(
                    index=int(data.get("index", state.get("next_tool_index", 0))),
                    id=str(block.get("id", "")),
                    name=str(block.get("name", "")),
                )
            )
    elif kind == "content_block_delta":
        delta = data.get("delta") or {}
        delta_type = delta.get("type")
        if delta_type == "text_delta":
            events.append(TextDelta(text=str(delta.get("text", ""))))
        elif delta_type == "input_json_delta":
            events.append(
                ToolCallArgsDelta(index=int(data.get("index", 0)), fragment=str(delta.get("partial_json", "")))
            )
    elif kind == "content_block_stop":
        events.append(BlockClose(index=int(data.get("index", 0))))
    elif kind == "message_delta":
        delta = data.get("delta") or {}
        usage = data.get("usage") or {}
        state["stop_reason"] = delta.get("stop_reason")
        state["stop_sequence"] = delta.get("stop_sequence")
        state["output_tokens"] = int(usage.get("output_tokens") or state.get("output_tokens") or 0)
    elif kind == "message_stop":
        state["stop_emitted"] = True
        events.append(
            Stop(
                stop_reason=StopReason.parse(state.get("stop_reason")),
                usage=CanonicalUsage(
                    input_tokens=int(state.get("input_tokens") or 0),
                    output_tokens=int(state.get("output_tokens") or 0),
                    cache_read_tokens=int(state.get("cache_read") or 0),
                    cache_creation_tokens=int(state.get("cache_creation") or 0),
                ),
                stop_sequence=state.get("stop_sequence"),
            )
        )
    elif kind == "ping":
        events.append(Ping())
    elif kind == "error":
        error = data.get("error") or {}
        events.append(
            StreamError(
                error=ProviderError(
                    str(error.get("message", "upstream stream error")),
                    upstream_status=500,
                    upstream_code=str(error.get("type", "api_error")),
                )
            )
        )
    return events


def stream_end_state(state: dict[str, Any]) -> list:
    """Emit the terminal Stop event when an upstream stream ends without one."""
    if state.get("stop_emitted"):
        return []
    state["stop_emitted"] = True
    return [
        Stop(
            stop_reason=StopReason.parse(state.get("stop_reason")),
            usage=CanonicalUsage(
                input_tokens=int(state.get("input_tokens") or 0),
                output_tokens=int(state.get("output_tokens") or 0),
            ),
        )
    ]


class AnthropicStreamSerializer:
    """Serializes canonical stream events into Anthropic SSE frames.

    The serializer maintains block bookkeeping: text and tool blocks are
    opened lazily on the first delta and closed when the next block opens or
    the message ends, so it can render canonical streams that lack explicit
    block boundaries (e.g. originating from an OpenAI upstream).
    """

    def __init__(self, *, model_alias: str) -> None:
        self._model = model_alias
        self._message_id = "msg_gateway"
        self._open_block: tuple[int, str] | None = None  # (index, kind)
        self._next_index = 0
        self._finished = False

    def _frame(self, event_type: str, data: dict[str, Any]) -> str:
        return f"event: {event_type}\ndata: {json.dumps(data, separators=(',', ':'), ensure_ascii=False)}\n\n"

    def _close_open_block(self) -> list[str]:
        if self._open_block is None:
            return []
        index, _kind = self._open_block
        self._open_block = None
        return [self._frame("content_block_stop", {"type": "content_block_stop", "index": index})]

    def handle(self, event) -> list[str]:  # CanonicalStreamEvent
        """Convert one canonical event into zero or more SSE frames."""
        out: list[str] = []
        if self._finished:
            return out
        if isinstance(event, StreamStart):
            self._message_id = event.message_id or self._message_id
            message = {
                "id": self._message_id,
                "type": "message",
                "role": "assistant",
                "model": self._model,
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {
                    "input_tokens": event.input_tokens or 0,
                    "output_tokens": 0,
                    "cache_read_input_tokens": 0,
                    "cache_creation_input_tokens": 0,
                },
            }
            out.append(self._frame("message_start", {"type": "message_start", "message": message}))
        elif isinstance(event, TextDelta):
            if self._open_block is None or self._open_block[1] != "text":
                out.extend(self._close_open_block())
                index = self._next_index
                self._next_index += 1
                self._open_block = (index, "text")
                out.append(
                    self._frame(
                        "content_block_start",
                        {
                            "type": "content_block_start",
                            "index": index,
                            "content_block": {"type": "text", "text": ""},
                        },
                    )
                )
            index = self._open_block[0]
            out.append(
                self._frame(
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": index,
                        "delta": {"type": "text_delta", "text": event.text},
                    },
                )
            )
        elif isinstance(event, ToolCallStart):
            out.extend(self._close_open_block())
            index = event.index if event.index >= 0 else self._next_index
            self._next_index = index + 1
            self._open_block = (index, "tool_use")
            out.append(
                self._frame(
                    "content_block_start",
                    {
                        "type": "content_block_start",
                        "index": index,
                        "content_block": {"type": "tool_use", "id": event.id, "name": event.name, "input": {}},
                    },
                )
            )
        elif isinstance(event, ToolCallArgsDelta):
            index = event.index if event.index >= 0 else (self._open_block[0] if self._open_block else 0)
            out.append(
                self._frame(
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": index,
                        "delta": {"type": "input_json_delta", "partial_json": event.fragment},
                    },
                )
            )
        elif isinstance(event, BlockClose):
            if self._open_block is not None and self._open_block[0] == event.index:
                out.extend(self._close_open_block())
        elif isinstance(event, Stop):
            out.extend(self._close_open_block())
            usage = event.usage
            out.append(
                self._frame(
                    "message_delta",
                    {
                        "type": "message_delta",
                        "delta": {
                            "stop_reason": event.stop_reason.for_anthropic(),
                            "stop_sequence": event.stop_sequence,
                        },
                        "usage": {
                            "output_tokens": usage.output_tokens,
                            "input_tokens": usage.input_tokens,
                            "cache_read_input_tokens": usage.cache_read_tokens,
                            "cache_creation_input_tokens": usage.cache_creation_tokens,
                        },
                    },
                )
            )
            out.append(self._frame("message_stop", {"type": "message_stop"}))
            self._finished = True
        elif isinstance(event, Ping):
            out.append(self._frame("ping", {"type": "ping"}))
        elif isinstance(event, StreamError):
            out.extend(self._close_open_block())
            out.append(
                self._frame(
                    "error",
                    {
                        "type": "error",
                        "error": {
                            "type": event.error.anthropic_error_type,
                            "message": event.error.message,
                        },
                    },
                )
            )
            self._finished = True
        return out


def parse_count_tokens_request(payload: dict[str, Any]) -> tuple[str, CanonicalRequest]:
    """Parse a ``/v1/messages/count_tokens`` request (subset of messages)."""
    alias, canonical = parse_chat_request(payload)
    return alias, canonical
