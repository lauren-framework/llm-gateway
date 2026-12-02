# Deployment

## Requirements

* Python 3.11+
* [uv](https://docs.astral.sh/uv/) for dependency management

## Run directly

```bash
uv sync                       # install dependencies (includes dev tools; use --no-dev for runtime only)
GATEWAY_CONFIG=litellm.yaml uv run llm-gateway
```

Environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `GATEWAY_CONFIG` | `litellm.yaml` | Path of the YAML configuration |
| `GATEWAY_HOST` | `0.0.0.0` | Bind address |
| `GATEWAY_PORT` | `4000` | Bind port |

Or with any ASGI server (the app object is built lazily on first access):

```bash
GATEWAY_CONFIG=litellm.yaml uvicorn llm_gateway.main:app --host 0.0.0.0 --port 4000
```

## Docker

```bash
docker build -t llm-gateway .
docker run --rm -p 4000:4000 \
  -e GATEWAY_CONFIG=/app/litellm.yaml \
  -e GATEWAY_MASTER_KEY=sk-master \
  -e ANTHROPIC_API_KEY=sk-ant-... \
  -v $PWD/litellm.yaml:/app/litellm.yaml:ro \
  llm-gateway
```

## Claude Code

Point Claude Code at the gateway — no other changes required:

```bash
ANTHROPIC_BASE_URL=http://127.0.0.1:4000 \
ANTHROPIC_AUTH_TOKEN=sk-master \
claude --model gpt-6-luna
```

The gateway accepts `Authorization: Bearer ...` and `x-api-key`, serves
`POST /v1/messages` (streaming and non-streaming) and
`POST /v1/messages/count_tokens`, preserves usage accounting and emits the
exact Anthropic SSE event sequence.

## Kubernetes

Readiness and liveness are separate concerns:

* `GET /health/liveliness` — process liveness (always `200` while serving).
* `GET /health/readiness` — `503` when no models are configured or every
  deployment's circuit breaker is open. Pair this with a preStop drain:
  uvicorn stops listening before `lifespan.shutdown` runs, so announce
  termination earlier (a `preStop` sleep) if you rely on readiness to leave
  load-balancer pools.

Graceful shutdown is built in: on SIGTERM the app drains in-flight requests,
closes upstream connection pools and flushes the optional SQLite store.

## Health endpoints

| Endpoint | Auth | Meaning |
| --- | --- | --- |
| `GET /` | none | Service banner, config version, model count |
| `GET /health` | none | Aggregate status + per-deployment circuit states |
| `GET /health/liveliness` | none | Liveness probe |
| `GET /health/readiness` | none | Readiness probe (`200`/`503`) |
| `GET /metrics` | admin | Prometheus exposition |
| `GET /config` | admin | Redacted configuration snapshot |
| `POST /config/reload` | admin | Hot reload from disk |
| `GET /requests` | admin | Recent request records (when persistence is on) |

## Scaling notes

* The gateway is stateless apart from the optional SQLite store: run as many
  replicas as needed behind a load balancer.
* Connection pools are per-deployment (`httpx.Limits`, 100 connections /
  20 keep-alive by default) sized for single-process use.
* `max_concurrent_requests` is per process; set it considering replica count
  and upstream capacity. Excess requests are rejected with `429` (load
  shedding) rather than queued.
* Metrics are process-local (Prometheus convention); aggregate by instance.
