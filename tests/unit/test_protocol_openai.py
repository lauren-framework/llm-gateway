"""Unit tests: OpenAI protocol transformers and stream serialization."""
from __future__ import annotations

import pytest

from llm_gateway.exceptions import InvalidRequestError, ProviderError
from llm_gateway.models.canonical import (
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
from llm_gateway.protocols.openai import (
    CompletionsStreamSerializer,
    OpenAIStreamSerializer,
    build_chat_payload,
    parse_chat_request,
    parse_chat_response,
    parse_completions_request,
    parse_embeddings_request,
    parse_stream_frame,
    serialize_chat_response,
    serialize_completions_response,
    serialize_embeddings_response,
    stream_end_state,
)


class TestParseChatRequest:
    def test_full_request(self) -> None:
        payload = {
            "model": "fast-model",
            "messages": [
                {"role": "system", "content": "Be brief."},
                {"role": "developer", "content": "Extra rules."},
                {"role": "user", "content": "Hello"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "lookup", "arguments": '{"q": "x"}'},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "call_1", "content": "result"},
            ],
            "tools": [{"type": "function", "function": {"name": "lookup", "description": "d", "parameters": {"type": "object"}}}],
            "tool_choice": "auto",
            "max_tokens": 100,
            "temperature": 0.2,
            "top_p": 0.5,
            "stop": ["END", "STOP"],
            "frequency_penalty": 0.1,
            "response_format": {"type": "json_object"},
        }
        alias, canonical = parse_chat_request(payload)
        assert alias == "fast-model"
        assert canonical.system == "Be brief.\nExtra rules."
        assert canonical.messages[2].content[0] == ToolResultBlock(call_id="call_1", content="result")
        assert canonical.messages[1].content[0] == ToolCallBlock(id="call_1", name="lookup", arguments={"q": "x"})
        assert canonical.tools[0].name == "lookup"
        assert canonical.params.tool_choice is not None and canonical.params.tool_choice.mode == "auto"
        assert canonical.params.stop_sequences == ("END", "STOP")
        assert canonical.params.extra["frequency_penalty"] == 0.1
        assert canonical.params.extra["response_format"] == {"type": "json_object"}

    def test_multimodal_content(self) -> None:
        _, canonical = parse_chat_request(
            {
                "model": "m",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "look"},
                            {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUFB"}},
                        ],
                    }
                ],
            }
        )
        assert canonical.messages[0].content[0].text == "look"
        assert canonical.messages[0].content[1] == ImageBlock(media_type="image/png", data="QUFB")

    def test_remote_image_becomes_text(self) -> None:
        _, canonical = parse_chat_request(
            {
                "model": "m",
                "messages": [
                    {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "https://x/img.png"}}]}
                ],
            }
        )
        assert "[image url:" in canonical.messages[0].content[0].text

    def test_tool_choice_variants(self) -> None:
        base = {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
        _, canonical = parse_chat_request({**base, "tool_choice": "none"})
        assert canonical.params.tool_choice.mode == "none"
        _, canonical = parse_chat_request({**base, "tool_choice": "required"})
        assert canonical.params.tool_choice.mode == "any"
        _, canonical = parse_chat_request(
            {**base, "tool_choice": {"type": "function", "function": {"name": "f"}}}
        )
        assert canonical.params.tool_choice.mode == "tool"
        assert canonical.params.tool_choice.name == "f"

    def test_max_completion_tokens_preferred(self) -> None:
        _, canonical = parse_chat_request(
            {"model": "m", "messages": [{"role": "user", "content": "hi"}], "max_completion_tokens": 77}
        )
        assert canonical.params.max_tokens == 77

    def test_n_greater_than_one_rejected(self) -> None:
        with pytest.raises(InvalidRequestError, match="n=1"):
            parse_chat_request(
                {"model": "m", "n": 3, "messages": [{"role": "user", "content": "hi"}]}
            )

    def test_validation_errors(self) -> None:
        with pytest.raises(InvalidRequestError):
            parse_chat_request({"messages": [{"role": "user", "content": "hi"}]})
        with pytest.raises(InvalidRequestError):
            parse_chat_request({"model": "m"})
        with pytest.raises(InvalidRequestError):
            parse_chat_request({"model": "m", "messages": [{"role": "alien", "content": "x"}]})
        with pytest.raises(InvalidRequestError):
            parse_chat_request(
                {
                    "model": "m",
                    "messages": [{"role": "user", "content": "hi"}],
                    "tools": [{"type": "function"}],
                }
            )

    def test_invalid_tool_arguments_kept_raw(self) -> None:
        _, canonical = parse_chat_request(
            {
                "model": "m",
                "messages": [
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {"id": "c", "type": "function", "function": {"name": "f", "arguments": "{broken"}}
                        ],
                    }
                ],
            }
        )
        assert canonical.messages[0].content[0].arguments == "{broken"

    def test_string_parameters_parsed(self) -> None:
        _, canonical = parse_chat_request(
            {
                "model": "m",
                "messages": [{"role": "user", "content": "hi"}],
                "tools": [
                    {"type": "function", "function": {"name": "f", "parameters": '{"type":"object"}'}}
                ],
            }
        )
        assert canonical.tools[0].parameters == {"type": "object"}


class TestBuildChatPayload:
    def test_payload_mapping(self) -> None:
        _, canonical = parse_chat_request(
            {
                "model": "m",
                "messages": [
                    {"role": "system", "content": "sys"},
                    {"role": "user", "content": "hi"},
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {"id": "c1", "type": "function", "function": {"name": "f", "arguments": '{"a":1}'}}
                        ],
                    },
                    {"role": "tool", "tool_call_id": "c1", "content": "out"},
                ],
                "tools": [{"type": "function", "function": {"name": "f", "parameters": {}}}],
                "tool_choice": "required",
                "stop": "END",
            }
        )
        payload = build_chat_payload(canonical)
        assert payload["messages"][0] == {"role": "system", "content": "sys"}
        assert payload["messages"][1] == {"role": "user", "content": "hi"}
        assert payload["messages"][2]["tool_calls"][0]["function"]["name"] == "f"
        assert payload["messages"][3] == {"role": "tool", "tool_call_id": "c1", "content": "out"}
        assert payload["tools"][0]["function"]["name"] == "f"
        assert payload["tool_choice"] == "required"
        assert payload["stop"] == ["END"]

    def test_extra_params_forwarded(self) -> None:
        _, canonical = parse_chat_request(
            {
                "model": "m",
                "messages": [{"role": "user", "content": "hi"}],
                "seed": 1234,
                "logprobs": True,
            }
        )
        payload = build_chat_payload(canonical)
        assert payload["seed"] == 1234
        assert payload["logprobs"] is True

    def test_stream_options_forwarded_when_streaming(self) -> None:
        _, canonical = parse_chat_request(
            {
                "model": "m",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": True,
                "stream_options": {"include_usage": True},
            }
        )
        payload = build_chat_payload(canonical)
        assert payload["stream"] is True
        assert payload["stream_options"] == {"include_usage": True}

    def test_tool_result_mixed_in_user_message(self) -> None:
        _, canonical = parse_chat_request(
            {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
        )
        from llm_gateway.models.canonical import CanonicalMessage, Role

        request = type(canonical)(
            model=canonical.model,
            messages=(
                CanonicalMessage(
                    role=Role.USER,
                    content=(
                        TextBlock("look"),
                        ToolResultBlock(call_id="c", content="r"),
                    ),
                ),
            ),
            params=canonical.params,
        )
        payload = build_chat_payload(request)
        assert payload["messages"][1] == {"role": "tool", "tool_call_id": "c", "content": "r"}


class TestSerializeChatResponse:
    def test_serialize(self) -> None:
        from llm_gateway.models.canonical import CanonicalResponse

        response = CanonicalResponse(
            id="chatcmpl_x",
            model="up",
            content=(TextBlock("Answer"), ToolCallBlock(id="c1", name="f", arguments={"x": 1})),
            stop_reason=StopReason.MAX_TOKENS,
            usage=CanonicalUsage(input_tokens=4, output_tokens=9),
            created=123,
        )
        payload = serialize_chat_response(response, model_alias="alias")
        assert payload["object"] == "chat.completion"
        assert payload["model"] == "alias"
        assert payload["choices"][0]["finish_reason"] == "length"
        assert payload["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"] == '{"x": 1}'
        assert payload["usage"] == {"prompt_tokens": 4, "completion_tokens": 9, "total_tokens": 13}


class TestCompletions:
    def test_parse_and_serialize(self) -> None:
        alias, canonical = parse_completions_request(
            {"model": "m", "prompt": "Once upon a time", "max_tokens": 10, "stop": "END"}
        )
        assert alias == "m"
        assert canonical.messages[0].text == "Once upon a time"
        from llm_gateway.models.canonical import CanonicalResponse

        payload = serialize_completions_response(
            CanonicalResponse(
                id="cmpl1",
                model="up",
                content=(TextBlock(" there lived"),),
                stop_reason=StopReason.END_TURN,
                usage=CanonicalUsage(input_tokens=4, output_tokens=3),
            ),
            model_alias="m",
        )
        assert payload["object"] == "text_completion"
        assert payload["choices"][0]["text"] == " there lived"

    def test_prompt_list_single(self) -> None:
        alias, canonical = parse_completions_request({"model": "m", "prompt": ["only"]})
        assert canonical.messages[0].text == "only"

    def test_prompt_errors(self) -> None:
        with pytest.raises(InvalidRequestError):
            parse_completions_request({"model": "m", "prompt": []})
        with pytest.raises(InvalidRequestError):
            parse_completions_request({"model": "m", "prompt": ["a", "b"]})
        with pytest.raises(InvalidRequestError):
            parse_completions_request({"model": "m", "prompt": 42})


class TestEmbeddings:
    def test_parse(self) -> None:
        alias, inputs = parse_embeddings_request({"model": "emb", "input": ["a", "b"]})
        assert alias == "emb"
        assert inputs == ["a", "b"]
        alias, inputs = parse_embeddings_request({"model": "emb", "input": "solo"})
        assert inputs == ["solo"]

    def test_parse_errors(self) -> None:
        with pytest.raises(InvalidRequestError):
            parse_embeddings_request({"model": "e", "input": [{"token": 1}]})
        with pytest.raises(InvalidRequestError):
            parse_embeddings_request({"input": "x"})
        with pytest.raises(InvalidRequestError):
            parse_embeddings_request([])

    def test_serialize_rewrites_model(self) -> None:
        payload = serialize_embeddings_response({"model": "up", "data": []}, model_alias="alias")
        assert payload["model"] == "alias"


class TestOpenAIStreamParsing:
    def setup_method(self) -> None:
        self.state: dict = {}

    def test_first_chunk_content_and_usage(self) -> None:
        events = parse_stream_frame(
            {
                "id": "c1",
                "object": "chat.completion.chunk",
                "model": "up",
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": "Hi"}, "finish_reason": None}],
            },
            self.state,
        )
        assert events[0] == StreamStart(message_id="c1", model="up")
        assert events[1] == TextDelta(text="Hi")

        events = parse_stream_frame(
            {
                "id": "c1",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            },
            self.state,
        )
        assert events == []
        end = stream_end_state(self.state)
        assert end == [Stop(stop_reason=StopReason.END_TURN, usage=CanonicalUsage(input_tokens=5, output_tokens=2))]

    def test_tool_call_chunks(self) -> None:
        events = parse_stream_frame(
            {
                "id": "c2",
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "tool_calls": [
                                {"index": 0, "id": "tc1", "type": "function", "function": {"name": "f", "arguments": ""}}
                            ]
                        },
                        "finish_reason": None,
                    }
                ],
            },
            self.state,
        )
        assert ToolCallStart(index=0, id="tc1", name="f") in events
        events = parse_stream_frame(
            {
                "id": "c2",
                "choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": "{\"a\":"}}]}}],
            },
            self.state,
        )
        assert ToolCallArgsDelta(index=0, fragment='{"a":') in events

    def test_finish_reason_captured(self) -> None:
        parse_stream_frame(
            {"id": "c", "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
            self.state,
        )
        end = stream_end_state(self.state)
        assert end[0].stop_reason is StopReason.TOOL_USE

    def test_end_state_only_once(self) -> None:
        assert stream_end_state(self.state)
        assert stream_end_state(self.state) == []

    def test_error_chunk_shape(self) -> None:
        # Pure error payloads are intercepted by the relay before frame parsing;
        # the parser itself ignores them defensively.
        assert parse_stream_frame({"error": {"message": "overloaded", "type": "server_error"}}, self.state) == []

    def test_non_dict_ignored(self) -> None:
        assert parse_stream_frame("nope", self.state) == []


class TestOpenAIStreamSerializer:
    def test_chunk_sequence_with_usage(self) -> None:
        serializer = OpenAIStreamSerializer(model_alias="alias", include_usage=True)
        frames = []
        for event in [
            StreamStart(message_id="c9", model="up"),
            TextDelta(text="Hey"),
            Stop(stop_reason=StopReason.END_TURN, usage=CanonicalUsage(input_tokens=2, output_tokens=1)),
        ]:
            frames.extend(serializer.handle(event))
        text = "".join(frames)
        assert '"object":"chat.completion.chunk"' in text
        assert '"model":"alias"' in text
        assert '"content":"Hey"' in text
        assert '"finish_reason":"stop"' in text
        assert '"prompt_tokens":2' in text
        assert text.rstrip().endswith("data: [DONE]")

    def test_ping_comment(self) -> None:
        serializer = OpenAIStreamSerializer(model_alias="a")
        assert "".join(serializer.handle(Ping())) == ": ping\n\n"

    def test_error_frame(self) -> None:
        serializer = OpenAIStreamSerializer(model_alias="a")
        text = "".join(
            serializer.handle(StreamError(error=ProviderError("kaput", upstream_status=500)))
        )
        assert '"error"' in text
        assert text.endswith("data: [DONE]\n\n")

    def test_no_usage_without_option(self) -> None:
        serializer = OpenAIStreamSerializer(model_alias="a", include_usage=False)
        text = "".join(
            serializer.handle(Stop(stop_reason=StopReason.END_TURN, usage=CanonicalUsage(1, 1)))
        )
        assert "prompt_tokens" not in text


class TestCompletionsStreamSerializer:
    def test_sequence(self) -> None:
        serializer = CompletionsStreamSerializer(model_alias="m", include_usage=True)
        frames = []
        for event in [
            StreamStart(message_id="cm1", model="up"),
            TextDelta(text="abc"),
            Stop(stop_reason=StopReason.END_TURN, usage=CanonicalUsage(3, 2)),
        ]:
            frames.extend(serializer.handle(event))
        text = "".join(frames)
        assert '"object":"text_completion"' in text
        assert '"text":"abc"' in text
        assert '"finish_reason":"stop"' in text
        assert '"prompt_tokens":3' in text
        assert text.rstrip().endswith("data: [DONE]")


class TestParseChatResponse:
    def test_parse(self) -> None:
        payload = {
            "id": "c1",
            "object": "chat.completion",
            "created": 1000,
            "model": "up",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "Hi",
                        "tool_calls": [
                            {"id": "t1", "type": "function", "function": {"name": "f", "arguments": '{"a": 1}'}}
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
        }
        response = parse_chat_response(payload)
        assert response.stop_reason is StopReason.TOOL_USE
        assert response.usage.total_tokens == 7
        assert response.content[1].arguments == {"a": 1}

    def test_no_choices_raises(self) -> None:
        with pytest.raises(ProviderError):
            parse_chat_response({"id": "x", "choices": []})

    def test_list_content(self) -> None:
        response = parse_chat_response(
            {
                "id": "x",
                "choices": [
                    {"message": {"role": "assistant", "content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}}
                ],
            }
        )
        assert response.text == "ab"
