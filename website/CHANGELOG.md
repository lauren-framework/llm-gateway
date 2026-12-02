# Changelog

All notable changes to the LLM Gateway Console are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project adheres to [Semantic Versioning](https://semver.org/).

## [1.1.0] - 2026-12-02

### Added

- Mobile-friendly pass across the whole console, verified end-to-end at
  390x844 and desktop widths:
  - proper mobile viewport metadata (`device-width`, `viewport-fit=cover`,
    theme-color for dark/light) and a safe-area-aware topbar, sheet and
    footer for notched phones;
  - the navigation sheet now closes automatically after choosing a view,
    nav rows have larger touch targets, and the topbar shows a compact
    status pill (replacing the version/uptime vitals) on small screens;
  - KPI cards, section headers and charts scale down gracefully; the
    catalog/keys/logs/breaker/health tables scroll horizontally with a
    visible "swipe" hint instead of crushing columns;
  - dialogs and alert dialogs are viewport-height clamped and scrollable
    with mobile-sized padding; table action buttons grow to 40px touch
    targets; tokens wrap instead of overflowing;
  - full-width, centered toasts on small screens (sonner); tap-highlight
    suppression, momentum scrolling and horizontal-overflow guards in the
    global stylesheet;
  - stacked (single-column) form grids on phones: router numeric fields,
    connection mode buttons, fallback-chain editor, health probe cards.

### Fixed

- "Reseed demo data" (and any explicit demo connect) now actually rebuilds
  the simulated gateway state — previously it only replaced the session and
  kept the old traffic, keys and deployments.
- The live-mode session paragraph in Console settings no longer breaks into
  narrow columns on small screens (inline code spans inside a flex
  paragraph).

[1.1.0]: https://github.com/llm-gateway/llm-gateway-admin-console/releases/tag/v1.1.0

## [1.0.0] - 2026-12-02

### Added

- Single-page administrative console for the Lauren LLM Gateway with nine
  views: Dashboard, Metrics, Request logs, Health & breakers, Models &
  deployments, Routing & reliability, Virtual keys, Configuration and
  Console settings.
- Two connection modes with a shared API surface:
  - **demo gateway** — an in-process simulation seeded from the example
    `litellm.yaml` (aliases, deployments, virtual keys) that continuously
    generates traffic, errors, failovers and breaker transitions, renders
    gateway-identical Prometheus exposition text, and exposes a full demo
    management plane (deployments CRUD, keys CRUD with reveal-once tokens,
    routing settings, YAML editor with validation, hot reload);
  - **live gateway** — authenticated server-side proxy to a real gateway's
    `/config`, `/metrics`, `/health` and `/requests`, including
    `POST /config/reload`; read-only by design, with the master key kept in
    an httpOnly cookie.
- Dashboard: request/success/latency(p50/p95/p99)/TTFT/token KPIs, per-minute
  traffic and percentile charts, status distribution, per-provider traffic,
  deployment health cards, recent requests, operational event feed.
- Prometheus metrics view: parsed `llm_gateway_*` families plus raw
  exposition text with copy-to-clipboard.
- Request log view: status/model/provider/stream filters, request-id search,
  pagination and a per-request metadata dialog.
- Health view: aggregate status, liveliness/readiness semantics, per-deployment
  breaker detail, and demo failure drills (trip/recover breakers, load burst).
- Router view: strategy selection, retries, `allowed_fails`, `cooldown_time`,
  fallback-chain editor, `drop_params`, `request_timeout`, concurrency limit.
- Virtual keys view: create with model restrictions/admin/expiry, reveal-once
  token, revoke/re-enable/delete, per-key usage counters.
- Configuration view: redacted snapshot, YAML source editor with save-time
  validation (tabs, quoting, required sections), atomic hot reload.
- Light/dark/system theme, responsive layout down to mobile widths, sticky
  footer, keyboard-accessible navigation.

### Fixed

- Prometheus histogram bucket labels in demo mode are rendered exactly as
  the gateway does (`{le="0.5",model="…"}`), after an initial format bug.

[1.0.0]: https://github.com/llm-gateway/llm-gateway-admin-console/releases/tag/v1.0.0
