# Architecture

The gateway is a Lauren application. Lauren provides HTTP routing,
controllers, dependency injection, middleware, guards, lifecycle and raw
streaming responses; everything LLM-specific lives in framework-independent
core services. The dependency graph is resolved once at application
construction (`LaurenFactory.create`) — a misconfigured gateway fails at
startup, never at request time.

## Layers

```
clients (Claude Code, OpenAI SDKs, curl)
   │
application layer (Lauren)
   ├── controllers:  AnthropicController, OpenAIController, operational
   ├── guards:       ApiKeyGuard (auth), AdminGuard
   ├── middleware:   RequestContextMiddleware, AccessLogMiddleware
   └── error handlers: protocol-aware normalization
   │
core layer (framework-independent)
   ├── Gateway            orchestration, retries, failover, concurrency
   ├── ConfigurationManager   YAML loading, validation, atomic snapshots
   ├── ModelRegistry      alias -> deployments (rebuilt on reload)
   ├── ModelRouter        strategies, fallbacks, health filtering
   ├── HealthManager      circuit breakers, readiness
   ├── MetricsManager     Prometheus exposition
   ├── StreamManager      SSE parsing, canonical relay
   ├── CredentialManager  `os.environ/...` resolution, redaction
   ├── VirtualKeyStore    master key + virtual keys (+ optional SQLite keys)
   ├── OperationalStore   optional SQLite persistence
   └── RetryPolicy / CircuitBreaker  resilience primitives
   │
provider layer (framework-independent)
   ├── ProviderAdapter (ABC)
   ├── AnthropicProvider        /v1/messages, count_tokens, thinking, tools
   ├── OpenAIProvider           /chat/completions, /embeddings
   └── OpenAICompatibleProvider self-hosted OpenAI-style servers
   │
protocol layer (framework-independent)
   ├── protocols/anthropic.py  request/response/stream transforms
   └── protocols/openai.py     request/response/stream transforms
   │
canonical model (models/canonical.py)
```

## Canonical intermediate representation

Every inbound request is parsed into a `CanonicalRequest` (messages, tools,
params, thinking) regardless of the client protocol; every upstream answer is
normalized into a `CanonicalResponse`; streaming traffic becomes a sequence
of canonical events (`StreamStart`, `TextDelta`, `ToolCallStart`,
`ToolCallArgsDelta`, `BlockClose`, `Stop`, `Ping`, `StreamError`).

This is what makes any-to-any translation possible:

```
Anthropic client ──► canonical ──► OpenAI upstream
OpenAI client   ──► canonical ──► Anthropic upstream
```

…for both JSON responses and SSE streams, including tool calls and usage
accounting. The `model` field in responses is always rewritten back to the
client-facing alias; upstream identifiers never leak.

## Request flow (non-streaming)

1. Guard authenticates the token (`Bearer` or `x-api-key`) and stores a
   `Principal` in request state.
2. Controller parses the body into the canonical model, enforces key-level
   model restrictions, and calls `Gateway.dispatch`.
3. The dynamic concurrency limiter admits or sheds (429) the request.
4. `Gateway` selects a deployment: strategy-ordered candidates filtered by
   circuit-breaker health, honoring per-request exclusion (failover) and
   fallback chains.
5. `ProviderManager` builds the upstream request (adapter), executes it on a
   pooled `httpx.AsyncClient`, and normalizes transport/timeout/HTTP errors
   into the gateway taxonomy.
6. Failures that are retryable (connection errors, timeouts, 429, 5xx) are
   retried with exponential backoff + jitter, failing over to the next
   deployment or fallback model.
7. The response is transformed to the client protocol; usage and latency are
   recorded; circuit breakers update.

## Request flow (streaming)

1. Steps 1–5 as above, but the provider call opens an `httpx` streaming
   response (`client.send(..., stream=True)`) — never buffered.
2. Receiving response headers is the **point of no return**: from there on
   the gateway never retries, it relays.
3. `StreamManager.relay` pulls upstream bytes, parses SSE frames
   (boundary-safe incremental parser), converts frames to canonical events,
   records TTFT and usage, serializes them in the client's protocol, and
   yields bytes to Lauren's raw `Response.stream`.
4. Client disconnects cancel the relay (Lauren cancels `Response.stream`
   producers). The relay's `finally` closes the upstream response, which
   cancels the upstream request — the provider stops generating. The same
   `finally` records latency, frees the concurrency slot and closes the SSE
   parser state.
5. Upstream disconnects mid-stream produce a protocol-correct error frame
   (`event: error` for Anthropic clients, a `data: {"error": ...}` frame for
   OpenAI clients).

## Configuration snapshots

`ConfigurationManager` validates YAML into a frozen Pydantic model and
publishes an immutable `ConfigSnapshot` (versioned). Reloads build a new
snapshot and swap it atomically; consumers (registry, router, health, key
store) subscribe and rebuild. A failed reload keeps the previous snapshot
serving traffic.

## Wiring

`application/modules.py` is the composition root: controllers and providers
are declared explicitly with `@module(...)`, and core services are bound
with `use_class` so the core layer never imports Lauren. Startup values
(`Bootstrap`: config path, overrides, test transports) are injected with
`use_value` from `create_app`.

## Failure taxonomy

`GatewayError` subclasses carry status, machine code, provider attribution
and retryability. `application/middleware/error_handlers.py` renders them in
the caller's protocol envelope — Anthropic `{"type": "error", "error": ...}`
for `/v1/messages`, OpenAI `{"error": ...}` elsewhere — and re-shapes
Lauren's own HTTP errors (401, 404, 413, 422) the same way.
