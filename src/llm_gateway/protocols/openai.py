"""OpenAI API protocol transformers.

Covers the Chat Completions API, the legacy Completions API, Embeddings, and
streaming (SSE chunks with the ``[DONE]`` sentinel). The same transformers
serve both OpenAI and OpenAI-compatible upstreams.
"""
from __future__ import annotations

import json
import time
from typing import Any

from llm_gateway.exceptions import InvalidRequestError, ProviderError
from llm_gateway.models.canonical import (
    BlockClose,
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
    ToolCallArgsDelta,
    ToolCallBlock,
    ToolCallStart,
    ToolChoice,
    ToolResultBlock,
)

__all__ = [
    "CompletionsStreamSerializer",
    "OpenAIStreamSerializer",
    "build_chat_payload",
    "parse_chat_request",
    "parse_completions_request",
    "parse_embeddings_request",
    "parse_stream_frame",
    "serialize_chat_response",
    "serialize_completions_response",
    "serialize_embeddings_response",
    "stream_end_state",
]


def _content_blocks(raw: Any, *, where: str) -> tuple:
    """Parse OpenAI message ``content`` (string or multimodal list)."""
    if raw is None:
        return ()
    if isinstance(raw, str):
        return (TextBlock(raw),)
    if isinstance(raw, list):
        blocks = []
        for i, part in enumerate(raw):
            if isinstance(part, str):
                blocks.append(TextBlock(part))
                continue
            if not isinstance(part, dict):
                raise InvalidRequestError(f"{where}.content[{i}] must be an object or string")
            part_type = part.get("type")
            if part_type == "text":
                blocks.append(TextBlock(str(part.get("text", ""))))
            elif part_type == "image_url":
                url = (part.get("image_url") or {}).get("url", "")
                if url.startswith("data:"):
                    header, _, data = url.partition(",")
                    media_type = header.removeprefix("data:").partition(";")[0] or "image/png"
                    blocks.append(ImageBlock(media_type=media_type, data=data))
                else:
                    blocks.append(TextBlock(f"[image url: {url}]"))
            else:
                raise InvalidRequestError(f"{where}.content[{i}]: unsupported part type '{part_type}'")
        return tuple(blocks)
    raise InvalidRequestError(f"{where}: content must be a string or list")


def _parse_tool_arguments(raw: Any, *, where: str) -> Any:
    """Parse tool call arguments (a JSON string per OpenAI wire format)."""
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return raw
        return parsed if isinstance(parsed, dict) else parsed
    return raw


def parse_chat_request(payload: dict[str, Any]) -> tuple[str, CanonicalRequest]:
    """Parse an OpenAI Chat Completions request into canonical form.

    Returns:
        ``(model_alias, canonical_request)``.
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
    messages: list[CanonicalMessage] = []
    for i, item in enumerate(raw_messages):
        if not isinstance(item, dict):
            raise InvalidRequestError(f"messages[{i}] must be an object")
        role = str(item.get("role", ""))
        where = f"messages[{i}]"
        if role in ("system", "developer"):
            text = item.get("content")
            if isinstance(text, str):
                system_parts.append(text)
            elif isinstance(text, list):
                system_parts.append("".join(b.get("text", "") for b in text if isinstance(b, dict)))
            continue
        if role == "tool":
            call_id = str(item.get("tool_call_id", ""))
            content = item.get("content")
            content_text = content if isinstance(content, str) else json.dumps(content) if content is not None else ""
            messages.append(
                CanonicalMessage(
                    role=Role.USER,
                    content=(ToolResultBlock(call_id=call_id, content=content_text),),
                )
            )
            continue
        if role == "user":
            messages.append(CanonicalMessage(role=Role.USER, content=_content_blocks(item.get("content"), where=where)))
            continue
        if role == "assistant":
            blocks: list[Any] = list(_content_blocks(item.get("content"), where=where))
            for j, tc in enumerate(item.get("tool_calls") or []):
                if not isinstance(tc, dict) or not isinstance(tc.get("function"), dict):
                    raise InvalidRequestError(f"{where}.tool_calls[{j}] must contain a function object")
                function = tc["function"]
                blocks.append(
                    ToolCallBlock(
                        id=str(tc.get("id", f"call_{i}_{j}")),
                        name=str(function.get("name", "")),
                        arguments=_parse_tool_arguments(function.get("arguments"), where=f"{where}.tool_calls[{j}]"),
                    )
                )
            messages.append(CanonicalMessage(role=Role.ASSISTANT, content=tuple(blocks)))
            continue
        raise InvalidRequestError(f"{where}: unsupported role '{role}'")

    tools: list[CanonicalTool] = []
    raw_tools = payload.get("tools")
    if isinstance(raw_tools, list):
        for i, tool in enumerate(raw_tools):
            if not isinstance(tool, dict) or not isinstance(tool.get("function"), dict):
                raise InvalidRequestError(f"tools[{i}] must be a function tool object")
            function = tool["function"]
            parameters = function.get("parameters")
            if isinstance(parameters, str):
                try:
                    parameters = json.loads(parameters)
                except ValueError:
                    parameters = {}
            tools.append(
                CanonicalTool(
                    name=str(function.get("name", "")),
                    description=str(function.get("description", "")),
                    parameters=parameters or {},
                )
            )

    tool_choice: ToolChoice | None = None
    raw_choice = payload.get("tool_choice")
    if raw_choice == "auto":
        tool_choice = ToolChoice(mode="auto")
    elif raw_choice == "none":
        tool_choice = ToolChoice(mode="none")
    elif raw_choice == "required":
        tool_choice = ToolChoice(mode="any")
    elif isinstance(raw_choice, dict) and isinstance(raw_choice.get("function"), dict):
        tool_choice = ToolChoice(mode="tool", name=str(raw_choice["function"].get("name", "")))

    stop = payload.get("stop")
    if isinstance(stop, str):
        stop_sequences = (stop,)
    elif isinstance(stop, list):
        stop_sequences = tuple(str(s) for s in stop)
    else:
        stop_sequences = ()

    max_tokens = payload.get("max_completion_tokens", payload.get("max_tokens"))
    n = payload.get("n", 1)
    if n not in (1, None):
        raise InvalidRequestError("only n=1 is supported by this gateway")

    stream_options = payload.get("stream_options") if isinstance(payload.get("stream_options"), dict) else None

    known = {
        "model", "messages", "tools", "tool_choice", "max_tokens", "max_completion_tokens",
        "temperature", "top_p", "stop", "stream", "n", "stream_options", "frequency_penalty",
        "presence_penalty", "logprobs", "top_logprobs", "response_format", "seed", "user",
        "logit_bias", "parallel_tool_calls", "service_tier", "reasoning_effort",
    }

    params = CanonicalParams(
        max_tokens=max_tokens,
        temperature=payload.get("temperature"),
        top_p=payload.get("top_p"),
        stop_sequences=stop_sequences,
        stream=bool(payload.get("stream", False)),
        tool_choice=tool_choice,
        stream_options=stream_options,
        extra={k: v for k, v in payload.items() if k in known - {"model", "messages", "tools", "tool_choice",
                                                                "max_tokens", "max_completion_tokens", "temperature",
                                                                "top_p", "stop", "stream", "n", "stream_options"}},
    )
    return alias, CanonicalRequest(
        model=alias,
        system="\n".join(p for p in system_parts if p),
        messages=tuple(messages),
        tools=tuple(tools),
        params=params,
    )


def build_chat_payload(request: CanonicalRequest) -> dict[str, Any]:
    """Build the OpenAI Chat Completions payload for an upstream call."""
    messages: list[dict[str, Any]] = []
    if request.system:
        messages.append({"role": "system", "content": request.system})
    for message in request.messages:
        if message.role is Role.USER:
            if len(message.content) == 1 and isinstance(message.content[0], ToolResultBlock):
                result = message.content[0]
                messages.append({"role": "tool", "tool_call_id": result.call_id, "content": result.content})
                continue
            if len(message.content) == 1 and isinstance(message.content[0], TextBlock):
                messages.append({"role": "user", "content": message.content[0].text})
                continue
            parts: list[dict[str, Any]] = []

            def _flush_parts(parts: list[dict[str, Any]] = parts) -> None:
                if parts:
                    messages.append({"role": "user", "content": list(parts)})
                    parts.clear()

            for block in message.content:
                if isinstance(block, TextBlock):
                    parts.append({"type": "text", "text": block.text})
                elif isinstance(block, ImageBlock):
                    parts.append(
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{block.media_type};base64,{block.data}"},
                        }
                    )
                elif isinstance(block, ToolResultBlock):
                    _flush_parts()
                    messages.append(
                        {"role": "tool", "tool_call_id": block.call_id, "content": block.content}
                    )
            _flush_parts()
            continue
        # assistant
        text = "".join(b.text for b in message.content if isinstance(b, TextBlock))
        tool_calls = []
        for block in message.content:
            if isinstance(block, ToolCallBlock):
                args = block.arguments if isinstance(block.arguments, str) else json.dumps(block.arguments)
                tool_calls.append(
                    {
                        "id": block.id,
                        "type": "function",
                        "function": {"name": block.name, "arguments": args},
                    }
                )
        entry: dict[str, Any] = {"role": "assistant", "content": text or None}
        if tool_calls:
            entry["tool_calls"] = tool_calls
        messages.append(entry)

    payload: dict[str, Any] = {"model": request.model, "messages": messages}
    params = request.params
    if params.max_tokens is not None:
        payload["max_tokens"] = params.max_tokens
    if params.temperature is not None:
        payload["temperature"] = params.temperature
    if params.top_p is not None:
        payload["top_p"] = params.top_p
    if params.stop_sequences:
        payload["stop"] = list(params.stop_sequences)
    if params.stream:
        payload["stream"] = True
        if params.stream_options is not None:
            payload["stream_options"] = params.stream_options
    if request.tools:
        payload["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters or {"type": "object", "properties": {}},
                },
            }
            for tool in request.tools
        ]
        if params.tool_choice is not None:
            mode = params.tool_choice.mode
            if mode == "auto":
                payload["tool_choice"] = "auto"
            elif mode == "none":
                payload["tool_choice"] = "none"
            elif mode == "any":
                payload["tool_choice"] = "required"
            elif mode == "tool":
                payload["tool_choice"] = {"type": "function", "function": {"name": params.tool_choice.name}}
    for key, value in params.extra.items():
        payload[key] = value
    return payload


def serialize_chat_response(response: CanonicalResponse, *, model_alias: str) -> dict[str, Any]:
    """Serialize a canonical response to the Chat Completions shape."""
    text = "".join(b.text for b in response.content if isinstance(b, TextBlock))
    tool_calls = [
        {
            "id": block.id,
            "type": "function",
            "function": {
                "name": block.name,
                "arguments": block.arguments if isinstance(block.arguments, str) else json.dumps(block.arguments),
            },
        }
        for block in response.content
        if isinstance(block, ToolCallBlock)
    ]
    message: dict[str, Any] = {"role": "assistant", "content": text or None}
    if tool_calls:
        message["tool_calls"] = tool_calls
    usage = response.usage
    return {
        "id": response.id or "chatcmpl-gateway",
        "object": "chat.completion",
        "created": response.created or int(time.time()),
        "model": model_alias,
        "choices": [
            {
                "index": 0,
                "message": message,
                "logprobs": None,
                "finish_reason": response.stop_reason.for_openai(),
            }
        ],
        "usage": {
            "prompt_tokens": usage.input_tokens,
            "completion_tokens": usage.output_tokens,
            "total_tokens": usage.total_tokens,
        },
    }


def parse_completions_request(payload: dict[str, Any]) -> tuple[str, CanonicalRequest]:
    """Parse a legacy ``/v1/completions`` request into canonical chat form."""
    if not isinstance(payload, dict):
        raise InvalidRequestError("request body must be a JSON object")
    alias = payload.get("model")
    if not alias:
        raise InvalidRequestError("'model' is required")
    prompt = payload.get("prompt")
    if isinstance(prompt, list):
        if not prompt:
            raise InvalidRequestError("'prompt' must not be empty")
        if len(prompt) > 1:
            raise InvalidRequestError("multiple prompts per request are not supported")
        prompt = prompt[0]
    if not isinstance(prompt, str):
        raise InvalidRequestError("'prompt' must be a string")
    stop = payload.get("stop")
    stop_sequences = (stop,) if isinstance(stop, str) else tuple(stop or ())
    params = CanonicalParams(
        max_tokens=payload.get("max_tokens"),
        temperature=payload.get("temperature"),
        top_p=payload.get("top_p"),
        stop_sequences=stop_sequences,
        stream=bool(payload.get("stream", False)),
    )
    return alias, CanonicalRequest(
        model=alias,
        messages=(CanonicalMessage(role=Role.USER, content=(TextBlock(prompt),)),),
        params=params,
    )


def serialize_completions_response(response: CanonicalResponse, *, model_alias: str) -> dict[str, Any]:
    """Serialize a canonical response to the legacy completion shape."""
    text = "".join(b.text for b in response.content if isinstance(b, TextBlock))
    usage = response.usage
    return {
        "id": response.id or "cmpl-gateway",
        "object": "text_completion",
        "created": response.created or int(time.time()),
        "model": model_alias,
        "choices": [{"index": 0, "text": text, "logprobs": None, "finish_reason": response.stop_reason.for_openai()}],
        "usage": {
            "prompt_tokens": usage.input_tokens,
            "completion_tokens": usage.output_tokens,
            "total_tokens": usage.total_tokens,
        },
    }


def parse_embeddings_request(payload: dict[str, Any]) -> tuple[str, list[str]]:
    """Parse an ``/v1/embeddings`` request.

    Returns:
        ``(model_alias, inputs)`` where ``inputs`` is a list of strings.
    """
    if not isinstance(payload, dict):
        raise InvalidRequestError("request body must be a JSON object")
    alias = payload.get("model")
    if not alias:
        raise InvalidRequestError("'model' is required")
    raw = payload.get("input")
    inputs: list[str]
    if isinstance(raw, str):
        inputs = [raw]
    elif isinstance(raw, list) and all(isinstance(item, str) for item in raw):
        inputs = list(raw)
    else:
        raise InvalidRequestError("'input' must be a string or a list of strings (token arrays are not supported)")
    return alias, inputs


def serialize_embeddings_response(payload: dict[str, Any], *, model_alias: str) -> dict[str, Any]:
    """Normalize an upstream embeddings response and rewrite the model name."""
    return {**payload, "model": model_alias}


def parse_stream_frame(data: dict[str, Any], state: dict[str, Any]) -> list:
    """Parse one OpenAI SSE chunk into canonical stream events.

    Args:
        data: The decoded ``data:`` JSON payload (``[DONE]`` handled by caller).
        state: Per-stream parser state.

    Returns:
        Zero or more canonical stream events.
    """
    events: list[Any] = []
    if not isinstance(data, dict):
        return events
    if "error" in data and "choices" not in data:
        # Pure error payloads are handled by the relay; ignore here.
        return events
    if state.get("first_chunk", True):
        state["first_chunk"] = False
        state["message_id"] = data.get("id", "chatcmpl-gateway")
        state["model"] = data.get("model", "")
        events.append(StreamStart(message_id=state["message_id"], model=state["model"]))
    choices = data.get("choices") or []
    usage = data.get("usage")
    if isinstance(usage, dict):
        state["usage"] = {
            "input_tokens": int(usage.get("prompt_tokens") or 0),
            "output_tokens": int(usage.get("completion_tokens") or 0),
        }
    if choices:
        choice = choices[0] or {}
        delta = choice.get("delta") or {}
        content = delta.get("content")
        if isinstance(content, str) and content:
            events.append(TextDelta(text=content))
        for tc in delta.get("tool_calls") or []:
            upstream_index = tc.get("index", 0)
            tool_map: dict[int, int] = state.setdefault("tool_map", {})
            if tc.get("id"):
                canonical_index = state.setdefault("next_block", 0)
                state["next_block"] = canonical_index + 1
                tool_map[upstream_index] = canonical_index
                function = tc.get("function") or {}
                events.append(
                    ToolCallStart(
                        index=canonical_index,
                        id=str(tc.get("id", "")),
                        name=str(function.get("name", "")),
                    )
                )
            arguments = (tc.get("function") or {}).get("arguments")
            if isinstance(arguments, str) and arguments:
                canonical_index = tool_map.setdefault(upstream_index, state.setdefault("next_block", 0))
                events.append(ToolCallArgsDelta(index=canonical_index, fragment=arguments))
        finish_reason = choice.get("finish_reason")
        if finish_reason:
            state["finish_reason"] = finish_reason
    return events


def stream_end_state(state: dict[str, Any]) -> list:
    """Emit the terminal Stop event when the upstream stream ends."""
    if state.get("stop_emitted"):
        return []
    state["stop_emitted"] = True
    usage_state = state.get("usage") or {}
    return [
        Stop(
            stop_reason=StopReason.parse(state.get("finish_reason")),
            usage=CanonicalUsage(
                input_tokens=int(usage_state.get("input_tokens") or 0),
                output_tokens=int(usage_state.get("output_tokens") or 0),
            ),
        )
    ]


class OpenAIStreamSerializer:
    """Serializes canonical stream events into OpenAI SSE chunk frames."""

    def __init__(self, *, model_alias: str, include_usage: bool = False) -> None:
        self._model = model_alias
        self._message_id = "chatcmpl-gateway"
        self._created = int(time.time())
        self._include_usage = include_usage
        self._finished = False

    def _chunk(self, delta: dict[str, Any], finish_reason: str | None = None) -> str:
        payload = {
            "id": self._message_id,
            "object": "chat.completion.chunk",
            "created": self._created,
            "model": self._model,
            "choices": [
                {"index": 0, "delta": delta, "logprobs": None, "finish_reason": finish_reason}
            ],
        }
        return f"data: {json.dumps(payload, separators=(',', ':'), ensure_ascii=False)}\n\n"

    def handle(self, event) -> list[str]:  # CanonicalStreamEvent
        """Convert one canonical event into zero or more SSE frames."""
        out: list[str] = []
        if self._finished:
            return out
        if isinstance(event, StreamStart):
            self._message_id = event.message_id or self._message_id
            out.append(self._chunk({"role": "assistant", "content": ""}))
        elif isinstance(event, TextDelta):
            out.append(self._chunk({"content": event.text}))
        elif isinstance(event, ToolCallStart):
            out.append(
                self._chunk(
                    {
                        "tool_calls": [
                            {
                                "index": event.index,
                                "id": event.id,
                                "type": "function",
                                "function": {"name": event.name, "arguments": ""},
                            }
                        ]
                    }
                )
            )
        elif isinstance(event, ToolCallArgsDelta):
            out.append(
                self._chunk(
                    {"tool_calls": [{"index": event.index, "function": {"arguments": event.fragment}}]}
                )
            )
        elif isinstance(event, BlockClose):
            return out  # OpenAI has no per-block stop frames
        elif isinstance(event, Ping):
            out.append(": ping\n\n")
        elif isinstance(event, Stop):
            out.append(self._chunk({}, finish_reason=event.stop_reason.for_openai()))
            if self._include_usage:
                usage_payload = {
                    "id": self._message_id,
                    "object": "chat.completion.chunk",
                    "created": self._created,
                    "model": self._model,
                    "choices": [],
                    "usage": {
                        "prompt_tokens": event.usage.input_tokens,
                        "completion_tokens": event.usage.output_tokens,
                        "total_tokens": event.usage.total_tokens,
                    },
                }
                out.append(f"data: {json.dumps(usage_payload, separators=(',', ':'))}\n\n")
            out.append("data: [DONE]\n\n")
            self._finished = True
        elif isinstance(event, StreamError):
            out.append(
                f"data: {json.dumps({'error': {'message': event.error.message, 'type': event.error.openai_error_type, 'code': event.error.error_code}}, separators=(',', ':'))}\n\n"
            )
            out.append("data: [DONE]\n\n")
            self._finished = True
        return out


class CompletionsStreamSerializer:
    """Serializes canonical stream events into legacy ``text_completion`` chunks."""

    def __init__(self, *, model_alias: str, include_usage: bool = False) -> None:
        self._model = model_alias
        self._message_id = "cmpl-gateway"
        self._created = int(time.time())
        self._include_usage = include_usage
        self._finished = False

    def _chunk(self, text: str | None, finish_reason: str | None = None, usage: dict | None = None) -> str:
        payload: dict[str, Any] = {
            "id": self._message_id,
            "object": "text_completion",
            "created": self._created,
            "model": self._model,
            "choices": [{"index": 0, "text": text or "", "logprobs": None, "finish_reason": finish_reason}],
        }
        if usage is not None:
            payload["usage"] = usage
        return f"data: {json.dumps(payload, separators=(',', ':'), ensure_ascii=False)}\n\n"

    def handle(self, event) -> list[str]:  # CanonicalStreamEvent
        """Convert one canonical event into zero or more SSE frames."""
        out: list[str] = []
        if self._finished:
            return out
        if isinstance(event, StreamStart):
            self._message_id = event.message_id or self._message_id
        elif isinstance(event, TextDelta):
            out.append(self._chunk(event.text))
        elif isinstance(event, Stop):
            usage = None
            if self._include_usage:
                usage = {
                    "prompt_tokens": event.usage.input_tokens,
                    "completion_tokens": event.usage.output_tokens,
                    "total_tokens": event.usage.total_tokens,
                }
            out.append(self._chunk("", finish_reason=event.stop_reason.for_openai(), usage=usage))
            out.append("data: [DONE]\n\n")
            self._finished = True
        elif isinstance(event, StreamError):
            out.append(
                "data: "
                + json.dumps(
                    {
                        "error": {
                            "message": event.error.message,
                            "type": event.error.openai_error_type,
                            "code": event.error.error_code,
                        }
                    },
                    separators=(",", ":"),
                )
                + "\n\n"
            )
            out.append("data: [DONE]\n\n")
            self._finished = True
        return out


def parse_chat_response(payload: dict[str, Any]) -> CanonicalResponse:
    """Parse an upstream Chat Completions JSON body into canonical form."""
    choices = payload.get("choices") or []
    if not choices:
        raise ProviderError("upstream response contained no choices", upstream_status=502)
    choice = choices[0] or {}
    message = choice.get("message") or {}
    blocks: list[Any] = []
    content = message.get("content")
    if isinstance(content, str) and content:
        blocks.append(TextBlock(content))
    elif isinstance(content, list):
        blocks.extend(TextBlock(str(part.get("text", ""))) for part in content if isinstance(part, dict))
    for tc in message.get("tool_calls") or []:
        function = tc.get("function") or {}
        blocks.append(
            ToolCallBlock(
                id=str(tc.get("id", "")),
                name=str(function.get("name", "")),
                arguments=_parse_tool_arguments(function.get("arguments"), where="tool_calls"),
            )
        )
    usage_raw = payload.get("usage") or {}
    usage = CanonicalUsage(
        input_tokens=int(usage_raw.get("prompt_tokens") or 0),
        output_tokens=int(usage_raw.get("completion_tokens") or 0),
    )
    return CanonicalResponse(
        id=str(payload.get("id", "")),
        model=str(payload.get("model", "")),
        content=tuple(blocks),
        stop_reason=StopReason.parse(choice.get("finish_reason")),
        usage=usage,
        created=int(payload.get("created") or time.time()),
        system_fingerprint=payload.get("system_fingerprint"),
    )
