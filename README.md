# LLM Gateway

<p align="center">
  <img src="https://raw.githubusercontent.com/lauren-framework/lauren-assets/refs/heads/main/framework/lauren-logo-only.png" width="40%" alt="Lauren framework logo">
</p>

<p align="center">
  <a href="https://www.python.org/downloads/">
    <img src="https://img.shields.io/badge/python-3.11%2B-34D058?logo=python&logoColor=white" alt="Python 3.11+">
  </a>
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/license-MIT-34D058" alt="MIT License">
  </a>
  <a href="https://lauren-py.dev">
    <img src="https://img.shields.io/badge/built%20with-Lauren-34D058" alt="Built with Lauren">
  </a>
</p>

A production-grade, LiteLLM-compatible LLM gateway built on the
[Lauren](https://lauren-py.dev) web framework. One process, one YAML file,
any provider: the gateway exposes Anthropic-compatible and OpenAI-compatible
HTTP APIs, routes model aliases to pluggable upstream deployments, and
streams responses transparently between client and provider.

```bash
ANTHROPIC_BASE_URL=http://127.0.0.1:4000 \
ANTHROPIC_AUTH_TOKEN=unused \
claude --model gpt-6-luna
```

## Features

- **Anthropic Messages API** — `POST /v1/messages` and
  `POST /v1/messages/count_tokens`, streaming and non-streaming, tool use,
  thinking parameters, usage preservation. Claude Code works unmodified.
- **OpenAI API** — `POST /v1/chat/completions`, `POST /v1/completions`,
  `POST /v1/embeddings`, `GET /v1/models`, SSE streaming.
- **LiteLLM-style YAML configuration** — `model_list` with
  `litellm_params`, environment interpolation ($VAR with
defaults), dotted-path overrides, validation with helpful
  errors, and atomic hot reload (`POST /config/reload`).
- **Provider adapters** — Anthropic, OpenAI, and OpenAI-compatible
  endpoints (configurable base URL, headers, TLS verification). Adapters
  are framework-independent and translate across protocols in both
  directions.
- **Routing** — multiple deployments per alias with `simple-shuffle`,
  `priority-based`, `round-robin` and `weighted` strategies, per-key model
  restrictions, fallback chains and automatic failover.
- **Reliability** — connection pooling, configurable timeouts, retry with
  exponential backoff + jitter, retryable-error classification, circuit
  breakers with half-open recovery, concurrency limits, graceful shutdown,
  and upstream cancellation on client disconnects.
- **Streaming done right** — incremental relay through Lauren's raw
  `Response.stream`: no buffering, preserved event boundaries, SSE for both
  formats, first-token timing, and cross-protocol translation
  (e.g. an Anthropic client talking to an OpenAI-compatible upstream).
- **Authentication** — gateway master key plus virtual API keys with model
  restrictions, admin permissions, expiry and revocation, implemented with
  Lauren guards and dependency injection.
- **Observability** — request ids, structured access logs (no prompts,
  completions or credentials), and Prometheus metrics at `/metrics`
  (requests, latency, TTFT, tokens, provider errors, active streams,
  circuit states). Optional SQLite persistence for operational records.
- **OpenAPI** — generated schema at `/openapi.json`.

## Quickstart

```bash
uv sync --extra dev
GATEWAY_CONFIG=litellm.yaml uv run llm-gateway          # or: uv run uvicorn llm_gateway.main:app
```

Example `litellm.yaml`:

```yaml
model_list:
  - model_name: gpt-6-luna
    litellm_params:
      model: anthropic/gpt-6-luna
      api_base: http://127.0.0.1:18765
      api_key: os.environ/ANTHROPIC_API_KEY

  - model_name: gpt-6-luna
    litellm_params:
      model: openai/gpt-6-luna
      api_base: http://127.0.0.1:18766/v1
      api_key: unused

litellm_settings:
  drop_params: true
  request_timeout: 300
  num_retries: 2

router_settings:
  routing_strategy: simple-shuffle
  fallbacks: []

general_settings:
  master_key: os.environ/GATEWAY_MASTER_KEY
```

Then:

```bash
curl http://127.0.0.1:4000/v1/messages \
  -H "x-api-key: $GATEWAY_MASTER_KEY" -H "anthropic-version: 2023-06-01" \
  -H "content-type: application/json" \
  -d '{"model":"gpt-6-luna","max_tokens":64,
       "messages":[{"role":"user","content":"Hello!"}]}'
```

## Configuration surface

| Section | Purpose |
| --- | --- |
| `model_list` | Deployments: `model_name` (client alias), `litellm_params` (`model` as `provider/model_id`, `api_base`, `api_key`, `timeout`, `verify`, `headers`), optional `priority`, `weight`, `model_info` |
| `litellm_settings` | `drop_params`, `request_timeout`, `num_retries` |
| `router_settings` | `routing_strategy`, `num_retries`, `fallbacks`, `cooldown_time`, `allowed_fails`, backoff knobs |
| `general_settings` | `master_key`, `virtual_keys`, `max_concurrent_requests`, `default_max_tokens` |
| `database` | Optional SQLite persistence (`enabled`, `url`) |

Routing notes: several entries may share a `model_name` (they become
deployments of one alias); exact duplicates (same alias, upstream model and
base) are rejected. Under `priority-based` routing the higher `priority`
wins; `weight` must be >= 1.

## Documentation

- [Architecture](docs/architecture.md)
- [Configuration reference](docs/configuration.md)
- [Streaming design](docs/streaming.md)
- [Deployment](docs/deployment.md)

## Development

```bash
uv sync --extra dev
uv run pytest                     # unit + integration + streaming + performance
uv run pytest --cov=llm_gateway --cov-report=term-missing
uv run ruff check src tests
uv run nox                        # lint + test matrix (see noxfile.py)
```

## License

MIT — see [LICENSE](LICENSE).
