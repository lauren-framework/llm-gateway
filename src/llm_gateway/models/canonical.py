"""Canonical intermediate representation shared by all protocol transformers.

Incoming requests are parsed into :class:`CanonicalRequest`, upstream answers
are normalized into :class:`CanonicalResponse`, and streaming traffic is
relayed as a sequence of :class:`CanonicalStreamEvent` objects. Protocol
transformers convert between these canonical objects and their wire formats
(Anthropic Messages API, OpenAI Chat Completions API).

The canonical layer is intentionally small: it models only what both protocol
families can express, so cross-protocol translation stays lossless for the
supported feature set.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from llm_gateway.exceptions import GatewayError


class Role(StrEnum):
    """Message roles in the canonical conversation model."""

    USER = "user"
    ASSISTANT = "assistant"


class StopReason(StrEnum):
    """Why generation stopped, normalized across providers."""

    END_TURN = "end_turn"
    MAX_TOKENS = "max_tokens"
    TOOL_USE = "tool_use"
    STOP_SEQUENCE = "stop_sequence"

    @classmethod
    def parse(cls, value: str | None) -> StopReason:
        """Parse a provider-specific stop reason into the canonical enum.

        Unknown values normalize to :attr:`END_TURN`.
        """
        if not value:
            return cls.END_TURN
        lowered = value.strip().lower()
        if lowered in ("length", "max_tokens", "max_completion_tokens"):
            return cls.MAX_TOKENS
        if lowered in ("tool_calls", "tool_use", "function_call"):
            return cls.TOOL_USE
        if lowered == "stop_sequence":
            return cls.STOP_SEQUENCE
        return cls.END_TURN

    def for_openai(self) -> str:
        """Map the canonical stop reason to the OpenAI ``finish_reason``."""
        return {
            StopReason.END_TURN: "stop",
            StopReason.MAX_TOKENS: "length",
            StopReason.TOOL_USE: "tool_calls",
            StopReason.STOP_SEQUENCE: "stop",
        }[self]

    def for_anthropic(self) -> str:
        """Map the canonical stop reason to the Anthropic ``stop_reason``."""
        return self.value


@dataclass(frozen=True)
class TextBlock:
    """A span of text inside a message."""

    text: str


@dataclass(frozen=True)
class ImageBlock:
    """A base64-encoded image attached to a message."""

    media_type: str
    data: str


@dataclass(frozen=True)
class ToolCallBlock:
    """An assistant request to invoke a tool."""

    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolResultBlock:
    """The result of a tool invocation, fed back to the model."""

    call_id: str
    content: str
    is_error: bool = False


CanonicalBlock = TextBlock | ImageBlock | ToolCallBlock | ToolResultBlock


@dataclass(frozen=True)
class CanonicalMessage:
    """A single message in the canonical conversation model."""

    role: Role
    content: tuple[CanonicalBlock, ...] = ()

    @property
    def text(self) -> str:
        """Concatenated text of all text blocks in this message."""
        return "".join(b.text for b in self.content if isinstance(b, TextBlock))


@dataclass(frozen=True)
class CanonicalTool:
    """A tool definition exposed to the model."""

    name: str
    description: str = ""
    parameters: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolChoice:
    """Which tool the model must use, if any."""

    mode: str  # "auto" | "any" | "tool" | "none"
    name: str | None = None


@dataclass(frozen=True)
class ThinkingConfig:
    """Extended-thinking configuration for providers that support it."""

    budget_tokens: int


@dataclass(frozen=True)
class CanonicalParams:
    """Generation parameters, normalized across providers."""

    max_tokens: int | None = None
    temperature: float | None = None
    top_p: float | None = None
    top_k: int | None = None
    stop_sequences: tuple[str, ...] = ()
    stream: bool = False
    tool_choice: ToolChoice | None = None
    thinking: ThinkingConfig | None = None
    stream_options: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CanonicalRequest:
    """A fully normalized inbound request, ready for provider transformation."""

    model: str
    messages: tuple[CanonicalMessage, ...]
    params: CanonicalParams
    system: str = ""
    tools: tuple[CanonicalTool, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CanonicalUsage:
    """Token accounting for one exchange."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        """Total tokens (input plus output)."""
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True)
class CanonicalResponse:
    """A normalized non-streaming completion."""

    id: str
    model: str
    content: tuple[CanonicalBlock, ...]
    stop_reason: StopReason
    usage: CanonicalUsage
    created: int = 0
    system_fingerprint: str | None = None

    @property
    def text(self) -> str:
        """Concatenated text of all text blocks in this response."""
        return "".join(b.text for b in self.content if isinstance(b, TextBlock))


# --- Streaming events ---------------------------------------------------------------


@dataclass(frozen=True)
class StreamStart:
    """The stream opened; carries the upstream message identity.

    Attributes:
        message_id: Upstream message identifier.
        model: Upstream model identifier.
        input_tokens: Prompt token count when the provider announces it at
            stream start; ``None`` when unknown.
    """

    message_id: str
    model: str
    input_tokens: int | None = None


@dataclass(frozen=True)
class TextDelta:
    """An incremental chunk of assistant text."""

    text: str


@dataclass(frozen=True)
class ToolCallStart:
    """A tool invocation block opened."""

    index: int
    id: str
    name: str


@dataclass(frozen=True)
class ToolCallArgsDelta:
    """A fragment of the JSON arguments of an open tool call."""

    index: int
    fragment: str


@dataclass(frozen=True)
class BlockClose:
    """The block at ``index`` is complete."""

    index: int


@dataclass(frozen=True)
class Stop:
    """The stream finished; final accounting and stop reason."""

    stop_reason: StopReason
    usage: CanonicalUsage
    stop_sequence: str | None = None


@dataclass(frozen=True)
class Ping:
    """A keep-alive ping frame."""

    pass


@dataclass(frozen=True)
class StreamError:
    """An error occurred mid-stream; carries a :class:`GatewayError`."""

    error: GatewayError


CanonicalStreamEvent = (
    StreamStart | TextDelta | ToolCallStart | ToolCallArgsDelta | BlockClose | Stop | Ping | StreamError
)
