# Changelog

All notable changes to this project are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project adheres to [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-02

### Added

- Lauren-based HTTP application: controllers for the Anthropic Messages API
  (`POST /v1/messages`, `POST /v1/messages/count_tokens`), the OpenAI API
  (`POST /v1/chat/completions`, `POST /v1/completions`,
  `POST /v1/embeddings`, `GET /v1/models`) and operations
  (`/health`, `/health/liveliness`, `/health/readiness`, `/metrics`,
  `/config`, `POST /config/reload`, `/requests`), plus OpenAPI generation at
  `/openapi.json`.
- LiteLLM-compatible YAML configuration: `model_list` with
  `litellm_params`, `${VAR}` / `${VAR:-default}` interpolation,
  `os.environ/NAME` credential references, dotted-path overrides, strict
  validation with precise errors, and atomic hot reload (failed reloads keep
  the previous snapshot serving).
- Provider adapters for Anthropic, OpenAI and OpenAI-compatible endpoints
  (configurable base URL, API key, custom headers, timeout, TLS
  verification, parameter passthrough with `drop_params` semantics).
  Adapters and the whole core layer are framework-independent.
- Canonical intermediate representation with full cross-protocol translation
  (Anthropic <-> OpenAI) for requests, responses, tool calls, images,
  thinking parameters, usage accounting and SSE streams in both directions.
- Streaming: raw byte relay through Lauren `Response.stream` — no buffering,
  preserved event ordering and SSE boundaries, first-token timing, upstream
  cancellation on client disconnect, protocol-correct error frames on
  upstream aborts, synthesized terminal events for incomplete streams.
- Routing: multiple deployments per alias with `simple-shuffle`,
  `priority-based`, `round-robin` and `weighted` strategies, per-request
  failover, fallback chains, circuit breakers with half-open recovery and
  health-aware selection.
- Reliability: connection pooling, configurable timeouts, retry policies
  with exponential backoff and jitter, retryable-error classification,
  concurrency limits with 429 load shedding, graceful shutdown.
- Authentication via Lauren guards: gateway master key, virtual keys with
  model restrictions, admin permission, expiration and revocation, optional
  SQLite-backed keys.
- Observability: request ids, structured JSON access logs (no prompts,
  completions or credentials), Prometheus metrics (requests, latency,
  time-to-first-token, tokens, provider errors, active streams, circuit
  states), redacted `/config` endpoint, optional SQLite request records.
- Test suite: 334 unit/integration/streaming/performance tests with mock
  upstream servers (no external credentials), coverage above 90%,
  ruff-clean source, nox sessions, prek/pre-commit configuration, Docker
  image and deployment documentation.

[1.0.0]: https://github.com/llm-gateway/llm-gateway/releases/tag/v1.0.0
