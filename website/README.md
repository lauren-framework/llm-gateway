# LLM Gateway Console

An extensive web administrative console for the
[Lauren LLM Gateway](https://lauren-py.dev) (`llm-gateway` v1.0.0). One page,
one session, two modes: explore every control against a **built-in demo
gateway** that simulates live traffic, failovers and circuit breakers — or
connect to a **real gateway** and read its operational API.

```text
┌──────────────────────────────────────────────────────────────────────┐
│  Browser (SPA)                                                       │
│    Dashboard · Metrics · Request logs · Health & breakers            │
│    Models & deployments · Routing & reliability · Virtual keys       │
│    Configuration · Console settings                                  │
└──────────────┬───────────────────────────────────────────────────────┘
               │ /api/session, /api/gw/*  (same-origin)
┌──────────────▼───────────────────────────────────────────────────────┐
│  Next.js route handlers (server)                                     │
│    demo mode  → built-in gateway simulation (in-process engine)      │
│    live mode  → authenticated proxy to the real gateway              │
│                 /config /metrics /health /requests /config/reload    │
└──────────────────────────────────────────────────────────────────────┘
```

## Highlights

- **Dashboard** — request/success/latency/TTFT/token KPIs, per-minute traffic
  and percentile charts, status distribution, per-provider traffic,
  deployment health strip, recent requests and a live operational event feed.
- **Metrics** — the gateway's Prometheus exposition (`llm_gateway_*`) rendered
  as tables and gauges, plus the raw text with one-click copy.
- **Request logs** — filterable by status / model / provider / streaming /
  request-id search, paginated, with a per-request metadata dialog. The
  gateway records no prompts, completions or credentials — and neither does
  the console.
- **Health & breakers** — aggregate status, liveliness/readiness semantics,
  per-deployment breaker detail, and (demo mode) failure drills: trip a
  breaker, inject a load burst, watch failover and half-open recovery.
- **Models & deployments** — the `model_list` as a live catalog: alias vs
  deployment, provider, upstream, API base, priority, weight, timeout, TLS
  verification, enable/disable, per-deployment 1h stats. Create, edit and
  remove deployments (demo mode).
- **Routing & reliability** — routing strategy (`simple-shuffle`,
  `priority-based`, `round-robin`, `weighted`), `num_retries`,
  `allowed_fails`, `cooldown_time`, fallback-chain editor, `drop_params`,
  `request_timeout`, concurrency limits.
- **Virtual keys** — scoped API keys with model restrictions, admin
  capability and expiry; tokens are shown exactly once (the gateway stores
  only SHA-256 hashes); revoke, re-enable, delete, per-key usage.
- **Configuration** — redacted snapshot (matching `GET /config`), YAML source
  editor with save-time validation, atomic hot reload (bumps the immutable
  snapshot version), and a summary of the gateway's secret-handling rules.
- **Console settings** — switch demo/live, reseed demo data, theme, session
  info. The live master key is kept in an httpOnly cookie used only by the
  server-side proxy; the UI never sees it.

## Mobile usage

The console is fully usable on a phone (verified at 390x844, works down to
~360px widths):

- **Navigation** — the sidebar collapses into a hamburger sheet (top-left);
  it closes by itself after you pick a view. The topbar keeps a compact
  gateway status pill, the mode badge and the theme/disconnect actions.
- **Tables** — wide operational tables (model catalog, virtual keys, request
  log, breakers, deployment state) scroll horizontally with a visible
  "swipe horizontally" hint on the last mobile row instead of squeezing
  columns; row actions keep 40px touch targets.
- **Forms and dialogs** — every dialog is clamped to the viewport height and
  scrolls; multi-column form grids stack into one column on phones.
- **Charts** — recharts containers shrink with the viewport; KPI cards drop
  to a two-column grid.
- **Toasts** — confirmation toasts span the full width near the bottom so
  they stay readable and tappable.
- **Notched devices** — safe-area padding on the topbar, sheet and footer;
  light/dark status-bar colors follow the theme.

Everything (demo simulation, CRUD, YAML editor, failure drills) works the
same on mobile as on desktop; live mode stays read-only there too.

## Quickstart

```bash
bun install
bun run dev          # http://localhost:3000
```

Open the console, choose **Demo gateway**, and the built-in simulation
immediately starts serving traffic seeded from the gateway's example
`litellm.yaml` (90 minutes of history plus a continuous request stream).

Production build:

```bash
bun run build
bun run start
```

### Connecting to a real gateway

Start the gateway (v1.0.0) and connect from the console's entry screen:

```bash
# on the gateway host
GATEWAY_CONFIG=litellm.yaml GATEWAY_MASTER_KEY=... uv run llm-gateway --port 4000
```

Enter **Live gateway** with the URL (e.g. `http://127.0.0.1:4000`) and the
master key. The console probes `/health` with `Authorization: Bearer …` and,
once connected, reads:

| Console source | Gateway endpoint                                  |
| -------------- | ------------------------------------------------- |
| Configuration  | `GET /config`, `POST /config/reload`              |
| Metrics        | `GET /metrics` (Prometheus text, parsed client-in) |
| Health         | `GET /health`, `/health/liveliness`, `/health/readiness` |
| Request log    | `GET /requests` (requires SQLite persistence on)  |

Live mode is intentionally read-only except for config reload: gateway
v1.0.0 has a file-based management plane (`litellm.yaml` +
`POST /config/reload`), and the console surfaces that honestly instead of
pretending to CRUD a live process.

## Architecture notes

- **Next.js 16 App Router + TypeScript**, Tailwind CSS 4, shadcn/ui, Recharts,
  TanStack Query (polling with `refetchInterval`), Zustand (view state),
  sonner (toasts), next-themes (dark/light).
- The demo gateway (`src/lib/sim/`) is a faithful simulation: strategy-aware
  deployment selection, retry + failover, breaker state machine
  (closed → open → half-open → closed) with `allowed_fails` and
  `cooldown_time`, Prometheus text rendering with the same metric names,
  labels and histogram buckets as `MetricsManager` in the Python gateway.
- Sessions are cookies (`gw_admin_session`, base64url JSON, httpOnly). Demo
  mode stores nothing sensitive; live mode stores the base URL + master key
  server-side only.
- State survives hot reloads via a `globalThis` singleton; the demo engine
  reseeds itself deterministically from the example YAML.

## Project layout

```text
src/
├── app/
│   ├── page.tsx                     # single-page console (SPA)
│   └── api/
│       ├── session/route.ts         # connect / disconnect / session info
│       └── gw/                      # gateway data + management plane
│           ├── overview/ models/ keys/ routing/
│           ├── metrics/ health/ requests/ events/ config/
├── components/console/
│   ├── console-app.tsx              # session gate + providers
│   ├── login-screen.tsx             # demo / live connection screen
│   ├── shell.tsx                    # sidebar + topbar + view switch
│   ├── widgets.tsx                  # KPI cards, badges, empty states
│   └── views/                       # dashboard, models, keys, routing,
│                                    # metrics, health, logs, config, settings
└── lib/
    ├── console-client.ts            # typed API client + formatters
    ├── console-store.ts             # Zustand UI state
    ├── prometheus.ts                # Prometheus text parser (live mode)
    ├── session.ts                   # cookie session + gateway proxy fetch
    └── sim/                         # demo gateway engine (types + engine)
```

## Versioning

- Console: **v1.1.0** (mobile-friendly release) — companion to
  `llm-gateway` v1.0.0.
- See `CHANGELOG.md`. Released as
  `llm-gateway-admin-console-v1.1.0.zip` (v1.0.0 remains available).
