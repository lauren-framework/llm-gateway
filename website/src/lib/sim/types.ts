/** Shared types for the admin console and the built-in gateway simulation. */

export type ProviderType = "anthropic" | "openai" | "openai_compatible";
export type BreakerState = "closed" | "open" | "half_open";
export type RoutingStrategy =
  | "simple-shuffle"
  | "priority-based"
  | "round-robin"
  | "weighted";
export type ConsoleMode = "demo" | "live";

/** One upstream deployment (a `model_list` entry in LiteLLM-style YAML). */
export interface Deployment {
  id: string;
  alias: string;
  provider: ProviderType;
  upstreamModel: string;
  apiBase: string;
  apiKeyMasked: string | null;
  priority: number;
  weight: number;
  timeout: number;
  verify: boolean;
  headers: Record<string, string>;
  enabled: boolean;
}

export interface VirtualKey {
  id: string;
  name: string;
  tokenPreview: string;
  modelsAllowed: string[] | null;
  admin: boolean;
  expiresAt: string | null;
  disabled: boolean;
  createdAt: number;
  requestCount: number;
  tokensIn: number;
  tokensOut: number;
}

/** Operational metadata of one completed request (mirrors the gateway log). */
export interface RequestRecord {
  id: number;
  ts: number;
  requestId: string;
  model: string;
  provider: ProviderType;
  deployment: string;
  status: number;
  latencyMs: number;
  ttftMs: number | null;
  inputTokens: number;
  outputTokens: number;
  stream: boolean;
  errorCode: string | null;
  keyName: string;
  api: "anthropic" | "openai";
  failovers: number;
}

export interface BreakerInfo {
  state: BreakerState;
  failures: number;
  lastError: string | null;
  openedAt: number | null;
}

export interface GatewayEvent {
  id: number;
  ts: number;
  kind: string;
  severity: "info" | "warning" | "error";
  message: string;
}

export interface MinuteBucket {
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
}

export interface RouterSettings {
  routing_strategy: RoutingStrategy;
  num_retries: number;
  allowed_fails: number;
  cooldown_time: number;
  fallbacks: { model: string; fallbacks: string[] }[];
}

export interface LiteLLMSettings {
  drop_params: boolean;
  request_timeout: number;
  num_retries: number;
}

export interface GeneralSettings {
  master_key_set: boolean;
  max_concurrent_requests: number;
  default_max_tokens: number;
  allow_anonymous: boolean;
}

export interface YamlError {
  line: number;
  message: string;
}

/** Redacted configuration snapshot — mirrors the gateway `GET /config` body. */
export interface ConfigSnapshot {
  version: string;
  source: string;
  model_list: {
    model_name: string;
    upstream_model: string;
    provider: string;
    api_base: string;
    api_key: string | null;
    priority: number;
    weight: number;
  }[];
  litellm_settings: { drop_params: boolean; request_timeout: number; num_retries: number };
  router_settings: RouterSettings;
  general_settings: {
    master_key: string | null;
    virtual_keys: {
      key_name: string;
      key_value: string;
      models_allowed: string[];
      admin: boolean;
      expires_at: string | null;
      disabled: boolean;
    }[];
    max_concurrent_requests: number;
    default_max_tokens: number;
    allow_anonymous: boolean;
  };
  database: { enabled: boolean; url: string };
}
