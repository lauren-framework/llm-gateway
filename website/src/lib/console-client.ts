/** Typed client for the console API. */

import type {
  BreakerState,
  ConfigSnapshot,
  Deployment,
  GatewayEvent,
  ProviderType,
  RequestRecord,
  VirtualKey,
  YamlError,
} from "./sim/types";

export type { Deployment, VirtualKey, RequestRecord, GatewayEvent, ConfigSnapshot, ProviderType, YamlError, BreakerState };

export interface SessionInfo {
  connected: boolean;
  mode?: "demo" | "live";
  base?: string | null;
  connectedAt?: number;
}

export interface Overview {
  mode: "demo" | "live";
  generatedAt: number;
  configVersion: string | null;
  uptimeSeconds: number | null;
  kpis: {
    total: number;
    ok: number;
    err: number;
    successRate: number;
    p50: number | null;
    p95: number | null;
    p99: number | null;
    ttftP50: number | null;
    ttftP95: number | null;
    tokensIn: number;
    tokensOut: number;
    activeStreams: number;
    concurrent: number;
    streamRequests: number | null;
  };
  series: {
    ts: number;
    total: number;
    ok: number;
    err: number;
    tokensIn: number;
    tokensOut: number;
    p50: number;
    p95: number;
    p99: number;
    ttftP50: number;
    ttftP95: number;
    streams: number;
  }[];
  byStatus: Record<string, number>;
  byModel: Record<string, { total: number; err: number }>;
  byProvider: Record<string, { total: number; err: number }>;
  providerErrors: Record<string, Record<string, number>>;
  deployments: {
    id: string;
    alias?: string;
    provider?: string;
    apiBase?: string;
    enabled?: boolean;
    state: string;
    status: string;
    lastError?: string | null;
  }[];
  overallHealth: string;
  recent: RequestRecord[];
  events: GatewayEvent[];
  metricsLatency?: { model: string; count: number; avgMs: number }[];
  metricsTtft?: { provider: string; count: number; avgMs: number }[];
}

export interface DeploymentWithStats extends Deployment {
  state: BreakerState;
  breakerFailures: number;
  lastError: string | null;
  stats: { total: number; err: number; p95: number; avgLatency: number };
}

export interface RoutingSettings {
  mode: "demo" | "live";
  readonly: boolean;
  router?: {
    routing_strategy: string;
    num_retries: number;
    allowed_fails: number;
    cooldown_time: number;
    fallbacks: { model: string; fallbacks: string[] }[];
  };
  litellm?: { drop_params: boolean; request_timeout: number; num_retries: number };
  general?: {
    master_key_set: boolean;
    max_concurrent_requests: number;
    default_max_tokens: number;
    allow_anonymous: boolean;
  };
  aliases?: string[];
}

export interface MetricsResponse {
  mode: "demo" | "live";
  text: string;
  parsed: {
    requests: { model: string; provider: string; status: string; count: number }[];
    tokens: { model: string; kind: string; count: number }[];
    providerErrors: { provider: string; code: string; count: number }[];
    latency: { model: string; count: number; avgMs: number }[];
    ttft: { provider: string; count: number; avgMs: number }[];
    gauges: { activeStreams: number; concurrent: number; reloadsSuccess: number; reloadsFailure: number };
  };
}

export interface HealthResponse {
  mode: "demo" | "live";
  readonly?: boolean;
  status: string;
  deployments: Record<string, { state: string; status: string; last_error?: string }>;
  models?: number;
  deployment_states?: Record<string, string>;
  uptime_seconds?: number;
  config_version?: string;
  error?: string;
}

export interface RequestsResponse {
  mode: "demo" | "live";
  total: number;
  data: RequestRecord[];
  persistent?: boolean;
}

export interface ConfigResponse {
  mode: "demo" | "live";
  readonly: boolean;
  snapshot: ConfigSnapshot | null;
  yaml: string | null;
  error?: string;
}

export interface EventsResponse {
  mode: "demo" | "live";
  data: GatewayEvent[];
}

export class ApiError extends Error {
  readonly status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { cache: "no-store", ...init });
  let body: unknown;
  try {
    body = await res.json();
  } catch {
    throw new ApiError(`Unexpected non-JSON response (HTTP ${res.status})`, res.status);
  }
  if (!res.ok) {
    const message =
      (body as { error?: string }).error ??
      (body as { message?: string }).message ??
      `Request failed (HTTP ${res.status})`;
    throw new ApiError(message, res.status);
  }
  return body as T;
}

export const api = {
  session: () => request<SessionInfo>("/api/session"),
  connect: (payload: { mode: "demo" | "live"; gatewayUrl?: string; masterKey?: string }) =>
    request<{ ok: true; mode: "demo" | "live"; base: string | null }>("/api/session", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(payload),
    }),
  disconnect: () => request<{ ok: true }>("/api/session", { method: "DELETE" }),

  overview: () => request<Overview>("/api/gw/overview"),
  models: () => request<{ mode: "demo" | "live"; data: DeploymentWithStats[]; readonly: boolean }>("/api/gw/models"),
  addModel: (payload: {
    alias: string;
    provider: ProviderType;
    upstreamModel: string;
    apiBase: string;
    priority?: number;
    weight?: number;
    timeout?: number;
    verify?: boolean;
  }) =>
    request<{ ok: true }>("/api/gw/models", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(payload),
    }),
  patchModel: (id: string, patch: Partial<Deployment>) =>
    request<{ ok: true }>(`/api/gw/models/${encodeURIComponent(id)}`, {
      method: "PATCH",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(patch),
    }),
  deleteModel: (id: string) =>
    request<{ ok: true }>(`/api/gw/models/${encodeURIComponent(id)}`, { method: "DELETE" }),

  keys: () => request<{ mode: "demo" | "live"; data: VirtualKey[]; readonly: boolean }>("/api/gw/keys"),
  createKey: (payload: { name: string; modelsAllowed: string[] | null; admin: boolean; expiresAt: string | null }) =>
    request<{ ok: true; token?: string }>("/api/gw/keys", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(payload),
    }),
  patchKey: (id: string, patch: { disabled?: boolean }) =>
    request<{ ok: true }>(`/api/gw/keys/${encodeURIComponent(id)}`, {
      method: "PATCH",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(patch),
    }),
  deleteKey: (id: string) =>
    request<{ ok: true }>(`/api/gw/keys/${encodeURIComponent(id)}`, { method: "DELETE" }),

  routing: () => request<RoutingSettings>("/api/gw/routing"),
  updateRouting: (payload: {
    router?: Partial<NonNullable<RoutingSettings["router"]>>;
    litellm?: Partial<NonNullable<RoutingSettings["litellm"]>>;
    general?: Partial<NonNullable<RoutingSettings["general"]>>;
  }) =>
    request<{ ok: true }>("/api/gw/routing", {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(payload),
    }),

  metrics: () => request<MetricsResponse>("/api/gw/metrics"),
  health: () => request<HealthResponse>("/api/gw/health"),
  healthAction: (payload: { action: string; deployment?: string; count?: number }) =>
    request<{ ok: true }>("/api/gw/health", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(payload),
    }),
  requests: (params: Record<string, string | number | undefined>) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== "" && v !== "all") qs.set(k, String(v));
    }
    return request<RequestsResponse>(`/api/gw/requests?${qs.toString()}`);
  },
  events: (limit = 50) => request<EventsResponse>(`/api/gw/events?limit=${limit}`),
  config: () => request<ConfigResponse>("/api/gw/config"),
  saveYaml: (yaml: string) =>
    request<{ ok: true }>("/api/gw/config", {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ yaml }),
    }),
  reloadConfig: () =>
    request<{ ok: true; version?: string; models?: number }>("/api/gw/config", { method: "POST" }),
};

export function formatNumber(value: number | null | undefined): string {
  if (value == null) return "—";
  if (Math.abs(value) >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`;
  if (Math.abs(value) >= 1_000) return `${(value / 1_000).toFixed(1)}k`;
  return String(Math.round(value * 100) / 100);
}

export function formatMs(value: number | null | undefined): string {
  if (value == null) return "—";
  if (value >= 1000) return `${(value / 1000).toFixed(2)}s`;
  return `${Math.round(value)}ms`;
}

export function formatUptime(seconds: number | null | undefined): string {
  if (seconds == null) return "—";
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (d > 0) return `${d}d ${h}h ${m}m`;
  if (h > 0) return `${h}h ${m}m ${s}s`;
  return `${m}m ${s}s`;
}

export function formatTime(ts: number): string {
  return new Date(ts).toLocaleTimeString("en-US", { hour12: false });
}

export function formatDateTime(ts: number): string {
  return new Date(ts).toLocaleString("en-US", { hour12: false });
}
