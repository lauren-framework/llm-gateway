# Streaming design

Streaming is a first-class requirement: the gateway must behave like the
provider — chunks flow as they arrive, event boundaries are preserved, and a
vanished client stops the upstream from generating.

## Plumbing

```
upstream (httpx stream, never buffered)
  └─► SSEParser           incremental, boundary-safe (\r\n, multi-line data, comments)
        └─► source frame parser    (protocols/anthropic.py or protocols/openai.py)
              └─► canonical events (StreamStart, TextDelta, ToolCall*, Stop, Ping, StreamError)
                    └─► metrics hooks (TTFT on first content, usage at Stop)
                          └─► target serializer (AnthropicStreamSerializer / OpenAIStreamSerializer)
                                └─► bytes ──► Lauren Response.stream ──► client
```

Design rules enforced by the implementation:

1. **No buffering.** The provider call uses `httpx` streaming mode
   (`client.send(request, stream=True)`); the relay yields each translated
   frame immediately. (Measured: a 2000-chunk stream peaks at ~1 MB in the
   relay, independent of stream length.)
2. **Ordering and boundaries preserved.** One canonical event in, one
   serialized frame out; frames are re-emitted in arrival order with exact
   SSE framing (`event: ...\ndata: ...\n\n`).
3. **Raw bytes end to end.** The gateway does not use typed streaming for
   `/v1/messages` or `/v1/chat/completions` — protocol-exact SSE requires
   Lauren's raw `Response.stream` with an async byte iterator.
4. **Minimal re-serialization.** Frames are parsed into canonical events to
   rewrite the model name, capture usage and normalize errors; everything
   else is reproduced faithfully.

## Same-protocol relay

Anthropic → Anthropic and OpenAI → OpenAI streams are reconstructed from
canonical events. For Anthropic this means the gateway emits a canonical
`message_start` (with the client-facing alias), the block lifecycle, and the
final `message_delta` + `message_stop` — matching what the Anthropic API
itself streams, which is what Claude Code requires.

## Cross-protocol translation

OpenAI chunk streams carry no upfront usage and announce tool calls as
`delta.tool_calls` fragments; Anthropic streams carry usage at
`message_start`/`message_delta` and tool arguments as `input_json_delta`.
The canonical event layer absorbs both:

| Upstream event | Canonical | Anthropic client sees | OpenAI client sees |
| --- | --- | --- | --- |
| `message_start` / role chunk | `StreamStart` | `message_start` (alias) | first chunk (`delta.role`) |
| `text_delta` / `delta.content` | `TextDelta` | `content_block_*` | content chunk |
| `tool_use` start / `tool_calls` | `ToolCallStart` | `content_block_start` (tool_use) | `delta.tool_calls` |
| `input_json_delta` / arguments | `ToolCallArgsDelta` | `input_json_delta` | `delta.tool_calls[].function.arguments` |
| `message_delta`+`message_stop` / finish+usage | `Stop` | `message_delta`, `message_stop` | finish chunk, optional usage chunk, `[DONE]` |
| `ping` | `Ping` | `event: ping` | `: ping` comment |

Block bookkeeping (open text/tool blocks and their indices) is owned by the
target serializer, so a source without explicit block boundaries (OpenAI)
still produces a well-formed Anthropic block sequence.

## Cancellation and cleanup

* Lauren cancels `Response.stream` producers when the client disconnects
  (it reads `http.disconnect` itself, one watcher per request).
* The gateway wraps the relay in a lifecycle iterator whose `finally` block
  runs on completion, cancellation or error: it closes the relay (which
  closes the upstream `httpx` response — cancelling the upstream request),
  records request latency and releases the concurrency slot. Streaming
  requests therefore hold a concurrency slot for the stream's entire
  lifetime.
* A provider that dies mid-stream becomes a protocol error frame:
  `event: error` (Anthropic clients) or `data: {"error": ...}` followed by
  `[DONE]` (OpenAI clients).
* A stream that ends without a terminal event (e.g. an Anthropic upstream
  that never sends `message_stop`) is closed with a synthesized `Stop` /
  terminal event so the client always sees a well-formed ending.

## Retry policy for streams

Retries are attempted only while nothing has been forwarded: failures
during connection or response-header reception (timeouts, `429`, `5xx`) are
retried and can fail over to another deployment. Once the first byte has
been sent to the client, the relay never retries — a mid-stream failure is
surfaced as an error frame, never a silent restart.
