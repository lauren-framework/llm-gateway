# Configuration reference

Configuration is a single YAML file in the LiteLLM dialect. The path comes
from `GATEWAY_CONFIG` (default `litellm.yaml`) or `create_app(config_path=...)`.
See the annotated example in [`litellm.yaml`](../litellm.yaml).

## Loading pipeline

1. **Environment interpolation** — `${VAR}` and `${VAR:-default}` are
   substituted across the file before parsing. A missing variable without a
   default is a startup error.
2. **Overrides** — `create_app(overrides={"litellm_settings.request_timeout": 30})`
   applies dotted-path overrides after parsing (highest precedence).
3. **Validation** — the document is validated into a frozen Pydantic model.
   Unknown sections or fields, unknown routing strategies, invalid provider
   prefixes, non-positive weights and other problems are reported with
   precise messages.
4. **Snapshot** — a versioned, immutable `ConfigSnapshot` is published and
   every subscriber (registry, router, health, key store, provider clients)
   rebuilds.

A reload (`POST /config/reload`) repeats steps 1–4. If anything fails, the
active snapshot keeps serving traffic and the endpoint returns 500 with the
validation error.

## model_list

Each entry is one **deployment**. Several entries may share `model_name`:
they become deployments of one alias for load balancing and failover. An
exact duplicate (same alias + upstream model + base URL) is rejected.

| Field | Meaning |
| --- | --- |
| `model_name` | Client-facing alias (what Claude Code / SDKs request) |
| `litellm_params.model` | `provider/model_id` — `anthropic/...` or `openai/...` |
| `litellm_params.api_base` | Upstream base URL. Anthropic bases point at the host root (`/v1/messages` is appended); OpenAI bases conventionally include `/v1` (LiteLLM convention) |
| `litellm_params.api_key` | Literal secret or `os.environ/NAME` reference |
| `litellm_params.custom_llm_provider` | Optional provider override when the model string has no prefix |
| `litellm_params.timeout` | Per-deployment timeout (seconds) overriding `litellm_settings.request_timeout` |
| `litellm_params.verify` | TLS verification for this deployment (default `true`) |
| `litellm_params.headers` | Extra headers for every upstream call (e.g. `anthropic-version`) |
| `priority` | Under `priority-based` routing, higher wins (default 0) |
| `weight` | Under `weighted` routing, relative share (default 1, must be >= 1) |
| `model_info` | Free-form metadata surfaced via `GET /v1/models` (`mode: chat|embedding`) |

## litellm_settings

| Key | Default | Meaning |
| --- | --- | --- |
| `drop_params` | `true` | Drop parameters the target provider does not support; when `false`, unsupported parameters produce a 400 |
| `request_timeout` | `600` | Upstream timeout in seconds (applies between stream chunks as well) |
| `num_retries` | `0` | Retries per request (0–10), exponential backoff with jitter |

## router_settings

| Key | Default | Meaning |
| --- | --- | --- |
| `routing_strategy` | `simple-shuffle` | `simple-shuffle`, `priority-based`, `round-robin`, `weighted` |
| `num_retries` | `0` | Same semantics as `litellm_settings.num_retries` (router value wins) |
| `fallbacks` | `[]` | List of mappings: `{"model_name": ["fallback-alias", ...]}`, `"*"` matches every alias |
| `allowed_fails` | `3` | Consecutive failures that trip a deployment's circuit breaker |
| `cooldown_time` | `5.0` | Seconds an open breaker waits before the half-open probe |
| `retry_backoff_base` | `0.5` | First retry delay in seconds |
| `retry_backoff_max` | `8.0` | Cap for a computed delay |

Retryable failures: connection errors, timeouts, `429`, `408`, and upstream
`5xx`. Client errors (`400`, `401`, `403`, `404`, `413`, `422`) are never
retried. **Streaming attempts are never retried once response headers have
been forwarded** — the relay owns the connection from there.

## general_settings

| Key | Default | Meaning |
| --- | --- | --- |
| `master_key` | `None` | Admin credential. Literal or `os.environ/NAME`. When neither a master key nor virtual keys are configured the gateway runs in anonymous mode: `/v1/*` accepts any token, admin endpoints stay protected |
| `virtual_keys` | `[]` | List of `{key_name, key_value, models_allowed, admin, expires_at, disabled}` |
| `max_concurrent_requests` | `100` | Concurrent in-flight requests (including streams); excess is shed with `429` |
| `default_max_tokens` | `4096` | Used when an OpenAI-style client omits `max_tokens` against an Anthropic upstream (Anthropic requires it) |
| `request_id_header` | `x-request-id` | Inbound header honored for tracing |

Virtual keys support key-level **model restrictions** (`models_allowed`,
empty = all), **admin permission** (`admin: true` — access to `/metrics`,
`/config`, `/config/reload`, `/requests`), **expiration** (`expires_at`,
ISO-8601) and **revocation** (`disabled: true`). When `database.enabled` is
true, keys stored in SQLite are honored as well (YAML keys first).

## database (optional)

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | `false` | Enable SQLite persistence |
| `url` | `sqlite:///./gateway.db` | `sqlite:///` URL |

When enabled the gateway persists virtual keys (hashed — key material is
never stored raw) and per-request operational records (model, provider,
status, latency, token counts, request id). Prompts, completions and
credentials are never persisted. Inspect records with
`GET /requests` (admin).

## Secrets and redaction

* `os.environ/NAME` and `env:NAME` references are resolved once at startup;
  a missing variable fails startup.
* `/config` renders the snapshot with every credential replaced by
  `**********`.
* Structured access logs contain method, path, status, duration and request
  id — never bodies, query strings, keys or prompts.
