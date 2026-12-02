"""Unit tests: Anthropic protocol transformers and stream serialization."""
from __future__ import annotations

import json

import pytest

from llm_gateway.exceptions import InvalidRequestError, ProviderError
from llm_gateway.models.canonical import (
    BlockClose,
    CanonicalUsage,
    ImageBlock,
    Ping,
    Stop,
    StopReason,
    StreamError,
    StreamStart,
    TextBlock,
    TextDelta,
    ToolCallArgsDelta,
    ToolCallBlock,
    ToolCallStart,
    ToolResultBlock,
)
from llm_gateway.protocols.anthropic import (
    AnthropicStreamSerializer,
    build_upstream_payload,
    parse_chat_request,
    parse_stream_frame,
    serialize_chat_response,
    stream_end_state,
)

REQUEST = {
    "model": "gpt-6-luna",
    "max_tokens": 128,
    "system": "You are helpful.",
    "temperature": 0.5,
    "top_p": 0.9,
    "top_k": 40,
    "stop_sequences": ["END"],
    "stream": False,
    "tools": [{"name": "get_weather", "description": "Weather lookup", "input_schema": {"type": "object"}}],
    "tool_choice": {"type": "tool", "name": "get_weather"},
    "thinking": {"type": "enabled", "budget_tokens": 2048},
    "metadata": {"user_id": "u1"},
    "messages": [
        {"role": "user", "content": "What is the weather?"},
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "Let me check."},
                {"type": "tool_use", "id": "tu_1", "name": "get_weather", "input": {"city": "Paris"}},
            ],
        },
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "tu_1", "content": "20C", "is_error": False}],
        },
    ],
}


class TestParseRequest:
    def test_full_request(self) -> None:
        alias, canonical = parse_chat_request(REQUEST)
        assert alias == "gpt-6-luna"
        assert canonical.system == "You are helpful."
        assert len(canonical.messages) == 3
        assert canonical.messages[1].content[1] == ToolCallBlock(id="tu_1", name="get_weather", arguments={"city": "Paris"})
        assert canonical.messages[2].content[0] == ToolResultBlock(call_id="tu_1", content="20C", is_error=False)
        assert canonical.tools[0].name == "get_weather"
        assert canonical.params.tool_choice is not None and canonical.params.tool_choice.name == "get_weather"
        assert canonical.params.thinking is not None and canonical.params.thinking.budget_tokens == 2048
        assert canonical.params.metadata == {"user_id": "u1"}
        assert canonical.params.stop_sequences == ("END",)

    def test_system_block_list(self) -> None:
        _, canonical = parse_chat_request(
            {"model": "m", "system": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}], "messages": [{"role": "user", "content": "hi"}]}
        )
        assert canonical.system == "a\nb"

    def test_image_block(self) -> None:
        _, canonical = parse_chat_request(
            {
                "model": "m",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}},
                            {"type": "text", "text": "what is this"},
                        ],
                    }
                ],
            }
        )
        assert canonical.messages[0].content[0] == ImageBlock(media_type="image/png", data="AAAA")

    def test_url_image_rejected(self) -> None:
        with pytest.raises(InvalidRequestError, match="base64"):
            parse_chat_request(
                {
                    "model": "m",
                    "messages": [
                        {"role": "user", "content": [{"type": "image", "source": {"type": "url", "url": "http://x"}}]}
                    ],
                }
            )

    def test_missing_model(self) -> None:
        with pytest.raises(InvalidRequestError, match="model"):
            parse_chat_request({"messages": [{"role": "user", "content": "hi"}]})

    def test_missing_messages(self) -> None:
        with pytest.raises(InvalidRequestError, match="messages"):
            parse_chat_request({"model": "m"})

    def test_empty_messages(self) -> None:
        with pytest.raises(InvalidRequestError, match="non-empty"):
            parse_chat_request({"model": "m", "messages": []})

    def test_bad_role(self) -> None:
        with pytest.raises(InvalidRequestError, match="role"):
            parse_chat_request({"model": "m", "messages": [{"role": "tool", "content": "x"}]})

    def test_unknown_block_type(self) -> None:
        with pytest.raises(InvalidRequestError, match="unsupported block"):
            parse_chat_request({"model": "m", "messages": [{"role": "user", "content": [{"type": "wat"}]}]})

    def test_tool_result_content_list(self) -> None:
        _, canonical = parse_chat_request(
            {
                "model": "m",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": "t1",
                                "content": [{"type": "text", "text": "part1"}, {"type": "text", "text": "part2"}],
                            }
                        ],
                    }
                ],
            }
        )
        assert canonical.messages[0].content[0].content == "part1part2"

    def test_thinking_blocks_dropped(self) -> None:
        _, canonical = parse_chat_request(
            {
                "model": "m",
                "messages": [
                    {
                        "role": "assistant",
                        "content": [
                            {"type": "thinking", "thinking": "...", "signature": "x"},
                            {"type": "text", "text": "answer"},
                        ],
                    }
                ],
            }
        )
        assert len(canonical.messages[0].content) == 1

    def test_unknown_top_level_fields_kept_in_extra(self) -> None:
        _, canonical = parse_chat_request(
            {"model": "m", "messages": [{"role": "user", "content": "hi"}], "some_future_field": 1}
        )
        assert canonical.params.extra == {"some_future_field": 1}


class TestBuildPayload:
    def test_full_payload(self) -> None:
        _, canonical = parse_chat_request(REQUEST)
        payload = build_upstream_payload(canonical)
        assert payload["model"] == "gpt-6-luna"
        assert payload["max_tokens"] == 128
        assert payload["system"] == "You are helpful."
        assert payload["stop_sequences"] == ["END"]
        assert payload["tool_choice"] == {"type": "tool", "name": "get_weather"}
        assert payload["thinking"] == {"type": "enabled", "budget_tokens": 2048}
        assert payload["metadata"] == {"user_id": "u1"}
        assert payload["tools"][0]["input_schema"] == {"type": "object"}
        # tool_result nested inside user message
        assert payload["messages"][2]["content"][0]["type"] == "tool_result"

    def test_default_max_tokens(self) -> None:
        _, canonical = parse_chat_request({"model": "m", "messages": [{"role": "user", "content": "hi"}]})
        payload = build_upstream_payload(canonical)
        assert payload["max_tokens"] == 4096

    def test_empty_content_becomes_empty_text(self) -> None:
        _, canonical = parse_chat_request(
            {"model": "m", "messages": [{"role": "user", "content": []}]}
        )
        payload = build_upstream_payload(canonical)
        assert payload["messages"][0]["content"] == [{"type": "text", "text": ""}]

    def test_tool_choice_auto(self) -> None:
        _, canonical = parse_chat_request(
            {
                "model": "m",
                "tool_choice": {"type": "auto"},
                "tools": [{"name": "t", "input_schema": {}}],
                "messages": [{"role": "user", "content": "hi"}],
            }
        )
        assert build_upstream_payload(canonical)["tool_choice"] == {"type": "auto"}


class TestSerializeResponse:
    def test_serialize(self) -> None:
        from llm_gateway.models.canonical import CanonicalResponse

        response = CanonicalResponse(
            id="msg_x",
            model="upstream-model",
            content=(TextBlock("Hi"), ToolCallBlock(id="tu_9", name="tool", arguments={"a": 1})),
            stop_reason=StopReason.TOOL_USE,
            usage=CanonicalUsage(input_tokens=5, output_tokens=6, cache_read_tokens=1, cache_creation_tokens=2),
        )
        payload = serialize_chat_response(response, model_alias="alias-1")
        assert payload["model"] == "alias-1"
        assert payload["stop_reason"] == "tool_use"
        assert payload["content"][1]["input"] == {"a": 1}
        assert payload["usage"]["input_tokens"] == 5
        assert payload["usage"]["cache_read_input_tokens"] == 1


class TestStreamParsing:
    STATE = {}

    def setup_method(self) -> None:
        self.state: dict = {}

    def _frame(self, event: str, data: dict) -> list:
        return parse_stream_frame(event, data, self.state)

    def test_message_start_captures_usage(self) -> None:
        events = self._frame(
            "message_start",
            {
                "type": "message_start",
                "message": {"id": "msg_1", "model": "up", "usage": {"input_tokens": 21}},
            },
        )
        assert events[0] == StreamStart(message_id="msg_1", model="up", input_tokens=21)
        assert self.state["input_tokens"] == 21

    def test_content_block_start_tool_use(self) -> None:
        events = self._frame(
            "content_block_start",
            {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "t1", "name": "f"}},
        )
        assert events == [ToolCallStart(index=0, id="t1", name="f")]

    def test_text_and_json_deltas(self) -> None:
        assert self._frame("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": "Hi"}}) == [
            TextDelta(text="Hi")
        ]
        assert self._frame(
            "content_block_delta", {"index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"a":'}}
        ) == [ToolCallArgsDelta(index=1, fragment='{"a":')]

    def test_block_stop(self) -> None:
        assert self._frame("content_block_stop", {"index": 0}) == [BlockClose(index=0)]

    def test_message_delta_then_stop(self) -> None:
        self._frame("message_start", {"message": {"id": "m", "model": "up", "usage": {"input_tokens": 3}}})
        self._frame("message_delta", {"delta": {"stop_reason": "max_tokens"}, "usage": {"output_tokens": 8}})
        events = self._frame("message_stop", {})
        assert events == [
            Stop(stop_reason=StopReason.MAX_TOKENS, usage=CanonicalUsage(input_tokens=3, output_tokens=8))
        ]

    def test_ping_and_error(self) -> None:
        assert self._frame("ping", {"type": "ping"}) == [Ping()]
        events = self._frame("error", {"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}})
        assert isinstance(events[0], StreamError)
        assert events[0].error.status_code == 500

    def test_non_dict_data_ignored(self) -> None:
        assert parse_stream_frame("ping", "junk", self.state) == []

    def test_stream_end_state_synthesizes_stop(self) -> None:
        state: dict = {"input_tokens": 4, "output_tokens": 2}
        events = stream_end_state(state)
        assert events == [Stop(stop_reason=StopReason.END_TURN, usage=CanonicalUsage(input_tokens=4, output_tokens=2))]
        assert stream_end_state(state) == []  # only once


class TestStreamSerializer:
    def test_full_anthropic_sequence(self) -> None:
        serializer = AnthropicStreamSerializer(model_alias="alias-x")
        frames: list[str] = []
        for event in [
            StreamStart(message_id="msg_1", model="up", input_tokens=9),
            TextDelta(text="Hello"),
            TextDelta(text=" world"),
            Stop(stop_reason=StopReason.END_TURN, usage=CanonicalUsage(input_tokens=9, output_tokens=3)),
        ]:
            frames.extend(serializer.handle(event))
        text = "".join(frames)
        assert "event: message_start" in text
        assert '"model":"alias-x"' in text
        assert text.index("message_start") < text.index("content_block_start") < text.index("content_block_delta")
        assert text.index("content_block_stop") < text.index("message_delta") < text.index("message_stop")
        assert '"input_tokens":9' in text
        assert '"output_tokens":3' in text

    def test_tool_use_sequence(self) -> None:
        serializer = AnthropicStreamSerializer(model_alias="alias")
        frames = []
        for event in [
            StreamStart(message_id="m", model="up"),
            ToolCallStart(index=0, id="tu_1", name="search"),
            ToolCallArgsDelta(index=0, fragment='{"q":'),
            ToolCallArgsDelta(index=0, fragment='"x"}'),
            Stop(stop_reason=StopReason.TOOL_USE, usage=CanonicalUsage(input_tokens=1, output_tokens=2)),
        ]:
            frames.extend(serializer.handle(event))
        text = "".join(frames)
        assert "tool_use" in text
        assert '"name":"search"' in text
        assert "input_json_delta" in text

    def test_block_close_explicit(self) -> None:
        serializer = AnthropicStreamSerializer(model_alias="a")
        frames = []
        for event in [StreamStart(message_id="m", model="up"), TextDelta(text="x"), BlockClose(index=0)]:
            frames.extend(serializer.handle(event))
        text = "".join(frames)
        assert text.index("content_block_stop") < len(text)

    def test_error_frame_mid_stream(self) -> None:
        serializer = AnthropicStreamSerializer(model_alias="a")
        serializer.handle(StreamStart(message_id="m", model="up"))
        serializer.handle(TextDelta(text="partial"))
        frames = serializer.handle(
            StreamError(error=ProviderError("boom", upstream_status=500, upstream_code="api_error"))
        )
        text = "".join(frames)
        assert "event: error" in text
        assert '"type":"api_error"' in text
        # serializer finished: further events ignored
        assert serializer.handle(TextDelta(text="more")) == []

    def test_ping_frame(self) -> None:
        serializer = AnthropicStreamSerializer(model_alias="a")
        text = "".join(serializer.handle(Ping()))
        assert "event: ping" in text

    def test_frames_are_valid_sse(self) -> None:
        serializer = AnthropicStreamSerializer(model_alias="a")
        frames = serializer.handle(StreamStart(message_id="m", model="up"))
        for frame in frames:
            assert frame.endswith("\n\n")
            event_line, data_line = frame.strip().split("\n")
            assert event_line.startswith("event: ")
            json.loads(data_line.removeprefix("data: "))
