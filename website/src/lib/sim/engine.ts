/**
 * Built-in gateway simulation.
 *
 * Demo mode backend for the administrative console: emulates the operational
 * surface of the LLM Gateway (`/config`, `/metrics`, `/health`, `/requests`)
 * and keeps a live traffic model running so every view has realistic data —
 * requests arrive continuously, deployments fail over, circuit breakers trip
 * and recover. State is process-local (globalThis) and seeds itself from the
 * gateway's example `litellm.yaml`.
 */
import type {
  BreakerInfo,
  ConfigSnapshot,
  Deployment,
  GatewayEvent,
  GeneralSettings,
  LiteLLMSettings,
  MinuteBucket,
  ProviderType,
  RequestRecord,
  RouterSettings,
  VirtualKey,
  YamlError,
} from "./types";

export const LATENCY_BUCKETS = [0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0];
export const TTFT_BUCKETS = [0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0];

const HISTORY_MINUTES = 90;
const REQUEST_BUFFER = 2500;
const EVENT_BUFFER = 200;
const TICK_MS = 2000;

interface Hist {
  counts: number[];
  total: number;
  count: number;
}

function newHist(): Hist {
  return { counts: new Array(LATENCY_BUCKETS.length + 1).fill(0), total: 0, count: 0 };
}

function histObserve(h: Hist, buckets: number[], value: number): void {
  let idx = buckets.length;
  for (let i = 0; i < buckets.length; i++) {
    if (value <= buckets[i]) {
      idx = i;
      break;
    }
  }
  for (let i = idx; i < h.counts.length; i++) h.counts[i]++;
  h.total += value;
  h.count++;
}

function histRender(name: string, h: Hist, buckets: number[], labels: string): string[] {
  const lp = labels ? `{${labels}}` : "";
  const lines: string[] = [];
  for (let i = 0; i < buckets.length; i++) {
    lines.push(`${name}_bucket{le="${buckets[i]}"${labels ? `,${labels}` : ""}} ${h.counts[i]}`);
  }
  lines.push(`${name}_bucket{le="+Inf"${labels ? `,${labels}` : ""}} ${h.counts[h.counts.length - 1]}`);
  lines.push(`${name}_sum${lp} ${h.total}`);
  lines.push(`${name}_count${lp} ${h.count}`);
  return lines;
}

function quantile(sorted: number[], q: number): number {
  if (sorted.length === 0) return 0;
  const pos = (sorted.length - 1) * q;
  const base = Math.floor(pos);
  const rest = pos - base;
  if (base + 1 < sorted.length) {
    return sorted[base] + rest * (sorted[base + 1] - sorted[base]);
  }
  return sorted[base];
}

function rnd(min: number, max: number): number {
  return min + Math.random() * (max - min);
}

function pick<T>(items: T[]): T {
  return items[Math.floor(Math.random() * items.length)];
}

function reqId(): string {
  let s = "";
  for (let i = 0; i < 12; i++) s += "0123456789abcdef"[Math.floor(Math.random() * 16)];
  return `req_${s}`;
}

interface SimState {
  deployments: Deployment[];
  keys: VirtualKey[];
  requests: RequestRecord[];
  nextRequestId: number;
  nextRecordId: number;
  nextEventId: number;
  history: MinuteBucket[];
  requestsTotal: Map<string, number>;
  latency: Map<string, Hist>;
  ttft: Map<string, Hist>;
  tokens: Map<string, number>;
  providerErrors: Map<string, number>;
  reloads: { success: number; failure: number };
  activeStreams: number;
  concurrent: number;
  breakers: Map<string, BreakerInfo>;
  router: RouterSettings;
  litellm: LiteLLMSettings;
  general: GeneralSettings;
  database: { enabled: boolean; url: string };
  events: GatewayEvent[];
  rrIndex: Map<string, number>;
  configVersion: number;
  configSource: string;
  yaml: string;
  timer: ReturnType<typeof setInterval> | null;
  lastTick: number;
  startedAt: number;
  masterKey: string;
}

function seedDeployments(): Deployment[] {
  return [
    {
      id: "anthropic/gpt-6-luna",
      alias: "gpt-6-luna",
      provider: "anthropic",
      upstreamModel: "gpt-6-luna",
      apiBase: "http://127.0.0.1:18765",
      apiKeyMasked: "**********",
      priority: 0,
      weight: 1,
      timeout: 300,
      verify: true,
      headers: { "anthropic-version": "2023-06-01" },
      enabled: true,
    },
    {
      id: "openai/gpt-6-luna",
      alias: "gpt-6-luna",
      provider: "openai",
      upstreamModel: "gpt-6-luna",
      apiBase: "http://127.0.0.1:18766/v1",
      apiKeyMasked: "**********",
      priority: 0,
      weight: 1,
      timeout: 300,
      verify: true,
      headers: {},
      enabled: true,
    },
    {
      id: "anthropic/gpt-6-luna-fast",
      alias: "gpt-6-luna-fast",
      provider: "anthropic",
      upstreamModel: "gpt-6-luna-fast",
      apiBase: "http://127.0.0.1:18765",
      apiKeyMasked: "**********",
      priority: 0,
      weight: 1,
      timeout: 60,
      verify: true,
      headers: { "anthropic-version": "2023-06-01" },
      enabled: true,
    },
    {
      id: "openai/text-embedding-small",
      alias: "text-embed",
      provider: "openai",
      upstreamModel: "text-embedding-small",
      apiBase: "http://127.0.0.1:18766/v1",
      apiKeyMasked: "**********",
      priority: 0,
      weight: 1,
      timeout: 300,
      verify: true,
      headers: {},
      enabled: true,
    },
  ];
}

function seedKeys(): VirtualKey[] {
  const now = Date.now();
  return [
    {
      id: "k-team-a",
      name: "team-a",
      tokenPreview: "sk-vk-…4f2a",
      modelsAllowed: ["gpt-6-luna", "gpt-6-luna-fast"],
      admin: false,
      expiresAt: null,
      disabled: false,
      createdAt: now - 86400_000 * 12,
      requestCount: 0,
      tokensIn: 0,
      tokensOut: 0,
    },
    {
      id: "k-ops",
      name: "ops",
      tokenPreview: "sk-vk-…9c1d",
      modelsAllowed: null,
      admin: true,
      expiresAt: null,
      disabled: false,
      createdAt: now - 86400_000 * 30,
      requestCount: 0,
      tokensIn: 0,
      tokensOut: 0,
    },
    {
      id: "k-ci",
      name: "ci-pipeline",
      tokenPreview: "sk-vk-…77b0",
      modelsAllowed: ["gpt-6-luna-fast", "text-embed"],
      admin: false,
      expiresAt: new Date(now + 86400_000 * 21).toISOString(),
      disabled: false,
      createdAt: now - 86400_000 * 3,
      requestCount: 0,
      tokensIn: 0,
      tokensOut: 0,
    },
  ];
}

function seedYaml(): string {
  return `# LiteLLM-compatible configuration for the LLM Gateway.
# Secrets resolve from the environment at startup: os.environ/NAME references
# and \$VAR / \${VAR:-default} interpolation apply to the whole file.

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
    priority: 0
    weight: 1
  - model_name: gpt-6-luna-fast
    litellm_params:
      model: anthropic/gpt-6-luna-fast
      api_base: http://127.0.0.1:18765
      api_key: os.environ/ANTHROPIC_API_KEY
      timeout: 60
      verify: true
      headers:
        anthropic-version: "2023-06-01"
  - model_name: text-embed
    litellm_params:
      model: openai/text-embedding-small
      api_base: http://127.0.0.1:18766/v1
      api_key: unused

litellm_settings:
  drop_params: true
  request_timeout: 300
  num_retries: 2

router_settings:
  routing_strategy: simple-shuffle
  num_retries: 2
  fallbacks: []
  allowed_fails: 3
  cooldown_time: 5.0

general_settings:
  master_key: os.environ/GATEWAY_MASTER_KEY
  virtual_keys:
    - key_name: team-a
      key_value: os.environ/TEAM_A_KEY
      models_allowed: [gpt-6-luna, gpt-6-luna-fast]
      admin: false
    - key_name: ops
      key_value: os.environ/OPS_KEY
      admin: true
  max_concurrent_requests: 100
  default_max_tokens: 4096

database:
  enabled: false
  url: sqlite:///./gateway.db
`;
}

function createState(): SimState {
  return {
    deployments: seedDeployments(),
    keys: seedKeys(),
    requests: [],
    nextRequestId: 1,
    nextRecordId: 1,
    nextEventId: 1,
    history: [],
    requestsTotal: new Map(),
    latency: new Map(),
    ttft: new Map(),
    tokens: new Map(),
    providerErrors: new Map(),
    reloads: { success: 2, failure: 0 },
    activeStreams: 0,
    concurrent: 0,
    breakers: new Map(),
    router: {
      routing_strategy: "simple-shuffle",
      num_retries: 2,
      allowed_fails: 3,
      cooldown_time: 5,
      fallbacks: [],
    },
    litellm: { drop_params: true, request_timeout: 300, num_retries: 2 },
    general: {
      master_key_set: true,
      max_concurrent_requests: 100,
      default_max_tokens: 4096,
      allow_anonymous: false,
    },
    database: { enabled: false, url: "sqlite:///./gateway.db" },
    events: [],
    rrIndex: new Map(),
    configVersion: 7,
    configSource: "GATEWAY_CONFIG=litellm.yaml",
    yaml: seedYaml(),
    timer: null,
    lastTick: Date.now(),
    startedAt: Date.now(),
    masterKey: "sk-gw-admin-demo",
  };
}

export class GatewaySim {
  private s: SimState;

  constructor() {
    this.s = createState();
    this.backfill();
    this.startTicker();
  }

  /** ~90 minutes of synthetic history so charts are populated immediately. */
  private backfill(): void {
    const now = Date.now();
    this.s.startedAt = now - HISTORY_MINUTES * 60_000;
    for (let m = HISTORY_MINUTES; m >= 1; m--) {
      const bucketTs = now - m * 60_000;
      // Gentle diurnal pattern with noise; occasional error spike.
      const phase = Math.sin((bucketTs / 3_600_000) * Math.PI * 2);
      const rate = Math.max(2, Math.round(9 + 5 * phase + rnd(-2.5, 2.5)));
      const spike = Math.random() < 0.06;
      const bucket: MinuteBucket = {
        ts: bucketTs,
        total: 0,
        ok: 0,
        err: 0,
        tokensIn: 0,
        tokensOut: 0,
        p50: 0,
        p95: 0,
        p99: 0,
        ttftP50: 0,
        ttftP95: 0,
        streams: 0,
      };
      const lats: number[] = [];
      const ttfts: number[] = [];
      for (let i = 0; i < rate; i++) {
        const ts = bucketTs + rnd(0, 59_000);
        const rec = this.simulateOne(ts, spike ? 0.45 : 0.055, false);
        bucket.total++;
        if (rec.status < 400) bucket.ok++;
        else bucket.err++;
        bucket.tokensIn += rec.inputTokens;
        bucket.tokensOut += rec.outputTokens;
        if (rec.stream) bucket.streams++;
        lats.push(rec.latencyMs);
        if (rec.ttftMs != null) ttfts.push(rec.ttftMs);
      }
      const sorted = [...lats].sort((a, b) => a - b);
      const ts = [...ttfts].sort((a, b) => a - b);
      bucket.p50 = quantile(sorted, 0.5);
      bucket.p95 = quantile(sorted, 0.95);
      bucket.p99 = quantile(sorted, 0.99);
      bucket.ttftP50 = quantile(ts, 0.5);
      bucket.ttftP95 = quantile(ts, 0.95);
      this.s.history.push(bucket);
    }
    // A couple of realistic past events.
    const t = now - 40 * 60_000;
    this.pushEvent(t, "breaker_open", "warning", "Circuit breaker opened for openai/gpt-6-luna after 3 consecutive 503s");
    this.pushEvent(t + 42_000, "breaker_recovered", "info", "Deployment openai/gpt-6-luna recovered (half-open probe succeeded)");
    this.pushEvent(now - 18 * 60_000, "reload_success", "info", "Configuration reloaded from litellm.yaml (snapshot v7)");
  }

  private pushEvent(ts: number, kind: string, severity: GatewayEvent["severity"], message: string): void {
    this.s.events.push({ id: this.s.nextEventId++, ts, kind, severity, message });
    if (this.s.events.length > EVENT_BUFFER) this.s.events.splice(0, this.s.events.length - EVENT_BUFFER);
  }

  private breaker(id: string): BreakerInfo {
    let b = this.s.breakers.get(id);
    if (!b) {
      b = { state: "closed", failures: 0, lastError: null, openedAt: null };
      this.s.breakers.set(id, b);
    }
    return b;
  }

  /** Select a deployment for an alias honouring the routing strategy. */
  private selectDeployment(alias: string): Deployment | null {
    const eligible = this.s.deployments.filter(
      (d) => d.alias === alias && d.enabled && this.breaker(d.id).state !== "open",
    );
    if (eligible.length === 0) return null;
    switch (this.s.router.routing_strategy) {
      case "priority-based": {
        const sorted = [...eligible].sort((a, b) => a.priority - b.priority);
        const best = sorted[0].priority;
        return pick(sorted.filter((d) => d.priority === best));
      }
      case "round-robin": {
        const idx = (this.s.rrIndex.get(alias) ?? 0) % eligible.length;
        this.s.rrIndex.set(alias, idx + 1);
        return [...eligible].sort((a, b) => a.id.localeCompare(b.id))[idx];
      }
      case "weighted": {
        const totalW = eligible.reduce((acc, d) => acc + Math.max(d.weight, 0), 0) || eligible.length;
        let r = Math.random() * totalW;
        for (const d of eligible) {
          r -= Math.max(d.weight, 0);
          if (r <= 0) return d;
        }
        return eligible[eligible.length - 1];
      }
      default:
        return pick(eligible);
    }
  }

  private nextFallbackFor(alias: string): string | null {
    const chain = this.s.router.fallbacks.find((f) => f.model === alias || f.model === "*");
    if (!chain || chain.fallbacks.length === 0) return null;
    return pick(chain.fallbacks);
  }

  /** Simulate a single request and fold it into metrics + log. */
  private simulateOne(ts: number, errorRate: number, accountKey: boolean): RequestRecord {
    const aliasRoll = Math.random();
    const alias = aliasRoll < 0.55 ? "gpt-6-luna" : aliasRoll < 0.85 ? "gpt-6-luna-fast" : "text-embed";
    const isEmbed = alias === "text-embed";
    let deployment = this.selectDeployment(alias);
    let failovers = 0;
    let status = 200;
    let errorCode: string | null = null;

    const fail = (code: string, http: number) => {
      status = http;
      errorCode = code;
    };

    if (!deployment) {
      const fb = this.nextFallbackFor(alias);
      if (fb) {
        deployment = this.selectDeployment(fb);
        if (deployment) failovers++;
      }
    }
    if (!deployment) {
      // Everything is tripped: immediate shed.
      const rec: RequestRecord = {
        id: this.s.nextRecordId++,
        ts,
        requestId: reqId(),
        model: alias,
        provider: "anthropic",
        deployment: "n/a",
        status: 503,
        latencyMs: rnd(2, 8),
        ttftMs: null,
        inputTokens: 0,
        outputTokens: 0,
        stream: false,
        errorCode: "no_deployments_available",
        keyName: "team-a",
        api: "anthropic",
        failovers: 0,
      };
      this.record(rec, false);
      return rec;
    }

    const provider = deployment.provider;
    const anthropic = provider === "anthropic";
    const roll = Math.random();
    if (roll < errorRate) {
      if (anthropic) {
        const e = Math.random();
        if (e < 0.45) fail("overloaded_error", 529);
        else if (e < 0.7) fail("rate_limit_error", 429);
        else if (e < 0.85) fail("api_error", 500);
        else fail("service_unavailable", 503);
      } else {
        const e = Math.random();
        if (e < 0.5) fail("rate_limited", 429);
        else if (e < 0.75) fail("internal_server_error", 500);
        else fail("service_unavailable", 503);
      }
    }

    let latency = isEmbed ? rnd(35, 95) : anthropic ? rnd(480, 1600) : rnd(280, 950);
    const stream = !isEmbed && Math.random() < 0.45;
    let ttft: number | null = stream && status === 200 ? (anthropic ? rnd(140, 420) : rnd(90, 300)) : null;

    if (status >= 500 && this.s.router.num_retries > 0) {
      // Try failover to a sibling deployment, then fallback chain.
      const siblings = this.s.deployments.filter(
        (d) => d.alias === alias && d.enabled && d.id !== deployment!.id && this.breaker(d.id).state !== "open",
      );
      let target = siblings.length > 0 ? pick(siblings) : null;
      if (!target) {
        const fb = this.nextFallbackFor(alias);
        if (fb) target = this.selectDeployment(fb);
      }
      if (target) {
        failovers++;
        status = 200;
        errorCode = null;
        deployment = target;
        latency *= rnd(1.5, 2.2);
        if (stream) ttft = (ttft ?? rnd(140, 420)) * 1.6;
        this.pushEvent(
          ts,
          "failover",
          "info",
          `Request ${""}failed over to ${target.id} after upstream error`,
        );
      } else {
        const b = this.breaker(deployment.id);
        b.failures++;
        b.lastError = errorCode;
        if (b.failures >= this.s.router.allowed_fails && b.state === "closed") {
          b.state = "open";
          b.openedAt = ts;
          this.pushEvent(ts, "breaker_open", "warning", `Circuit breaker opened for ${deployment.id} after ${b.failures} consecutive failures (${errorCode})`);
        }
        latency *= rnd(1.2, 1.6);
      }
    } else if (status >= 400) {
      const b = this.breaker(deployment.id);
      if (status >= 500) {
        b.failures++;
        b.lastError = errorCode;
        if (b.failures >= this.s.router.allowed_fails && b.state !== "open") {
          b.state = "open";
          b.openedAt = ts;
          this.pushEvent(ts, "breaker_open", "warning", `Circuit breaker opened for ${deployment.id} after ${b.failures} consecutive failures (${errorCode})`);
        }
      }
    } else {
      const b = this.breaker(deployment.id);
      if (b.state === "half_open") {
        b.state = "closed";
        b.failures = 0;
        b.lastError = null;
        b.openedAt = null;
        this.pushEvent(ts, "breaker_recovered", "info", `Deployment ${deployment.id} recovered (half-open probe succeeded)`);
      } else if (b.state === "closed" && b.failures > 0) {
        b.failures = 0;
      }
    }

    const finalProvider = deployment.provider;
    const inputTokens = isEmbed ? Math.round(rnd(40, 320)) : Math.round(rnd(250, 1900));
    const outputTokens = isEmbed || status >= 400 ? 0 : Math.round(rnd(120, 1400));
    const key = accountKey ? this.attributedKey() : "team-a";
    const rec: RequestRecord = {
      id: this.s.nextRecordId++,
      ts,
      requestId: reqId(),
      model: alias,
      provider: finalProvider,
      deployment: deployment.id,
      status,
      latencyMs: Math.round(latency),
      ttftMs: ttft != null ? Math.round(ttft) : null,
      inputTokens: status >= 400 ? 0 : inputTokens,
      outputTokens,
      stream,
      errorCode,
      keyName: key,
      api: Math.random() < 0.5 ? "anthropic" : "openai",
      failovers,
    };
    this.record(rec, accountKey);
    return rec;
  }

  private attributedKey(): string {
    const r = Math.random();
    if (r < 0.6) return "team-a";
    if (r < 0.85) return "ops";
    return "ci-pipeline";
  }

  private record(rec: RequestRecord, accountKey: boolean): void {
    // Request log buffer.
    this.s.requests.push(rec);
    if (this.s.requests.length > REQUEST_BUFFER) {
      this.s.requests.splice(0, this.s.requests.length - REQUEST_BUFFER);
    }
    // Counters.
    const statusKey = `${rec.model}|${rec.provider}|${rec.status}`;
    this.s.requestsTotal.set(statusKey, (this.s.requestsTotal.get(statusKey) ?? 0) + 1);
    const lh = this.s.latency.get(rec.model) ?? newHist();
    histObserve(lh, LATENCY_BUCKETS, rec.latencyMs / 1000);
    this.s.latency.set(rec.model, lh);
    if (rec.ttftMs != null) {
      const th = this.s.ttft.get(rec.provider) ?? newHist();
      histObserve(th, TTFT_BUCKETS, rec.ttftMs / 1000);
      this.s.ttft.set(rec.provider, th);
    }
    this.s.tokens.set(`${rec.model}|input`, (this.s.tokens.get(`${rec.model}|input`) ?? 0) + rec.inputTokens);
    this.s.tokens.set(`${rec.model}|output`, (this.s.tokens.get(`${rec.model}|output`) ?? 0) + rec.outputTokens);
    if (rec.status >= 400) {
      const code = rec.errorCode ?? String(rec.status);
      const pk = `${rec.provider}|${code}`;
      this.s.providerErrors.set(pk, (this.s.providerErrors.get(pk) ?? 0) + 1);
    }
    if (accountKey) {
      const key = this.s.keys.find((k) => k.name === rec.keyName);
      if (key) {
        key.requestCount++;
        key.tokensIn += rec.inputTokens;
        key.tokensOut += rec.outputTokens;
      }
    }
    // Fold into the current minute bucket.
    const minute = Math.floor(rec.ts / 60_000) * 60_000;
    let bucket = this.s.history.find((b) => b.ts === minute);
    if (!bucket) {
      bucket = {
        ts: minute,
        total: 0,
        ok: 0,
        err: 0,
        tokensIn: 0,
        tokensOut: 0,
        p50: 0,
        p95: 0,
        p99: 0,
        ttftP50: 0,
        ttftP95: 0,
        streams: 0,
      };
      this.s.history.push(bucket);
      if (this.s.history.length > HISTORY_MINUTES + 5) this.s.history.shift();
    }
    bucket.total++;
    if (rec.status < 400) bucket.ok++;
    else bucket.err++;
    bucket.tokensIn += rec.inputTokens;
    bucket.tokensOut += rec.outputTokens;
    if (rec.stream) bucket.streams++;
  }

  /** Advance breaker timers (open -> half_open after cooldown). */
  private advanceBreakers(now: number): void {
    for (const [id, b] of this.s.breakers) {
      if (b.state === "open" && b.openedAt != null && now - b.openedAt >= this.s.router.cooldown_time * 1000) {
        b.state = "half_open";
        this.pushEvent(now, "breaker_half_open", "info", `Circuit breaker for ${id} is half-open: admitting a probe request`);
      }
    }
  }

  /** One traffic tick. */
  private tick(): void {
    const now = Date.now();
    this.advanceBreakers(now);
    const phase = Math.sin((now / 3_600_000) * Math.PI * 2);
    const n = Math.max(1, Math.round(3 + 2 * phase + rnd(-1, 1.4)));
    for (let i = 0; i < n; i++) {
      this.simulateOne(now - Math.round(rnd(0, TICK_MS)), 0.05, true);
    }
    // Gauges random-walk.
    const streamTarget = Math.round(rnd(1, 7));
    this.s.activeStreams = Math.max(0, this.s.activeStreams + (streamTarget > this.s.activeStreams ? 1 : streamTarget < this.s.activeStreams ? -1 : 0));
    const concTarget = Math.round(rnd(2, 14));
    this.s.concurrent = Math.max(0, this.s.concurrent + Math.sign(concTarget - this.s.concurrent));
    // Recompute percentiles for buckets of the last 2 minutes.
    for (const b of this.s.history.slice(-2)) {
      const recs = this.s.requests.filter((r) => Math.floor(r.ts / 60_000) * 60_000 === b.ts);
      const lats = recs.map((r) => r.latencyMs).sort((a, b2) => a - b2);
      const ttfts = recs.filter((r) => r.ttftMs != null).map((r) => r.ttftMs as number).sort((a, b2) => a - b2);
      b.p50 = quantile(lats, 0.5);
      b.p95 = quantile(lats, 0.95);
      b.p99 = quantile(lats, 0.99);
      b.ttftP50 = quantile(ttfts, 0.5);
      b.ttftP95 = quantile(ttfts, 0.95);
    }
    this.s.lastTick = now;
  }

  private startTicker(): void {
    if (this.s.timer) return;
    this.s.timer = setInterval(() => this.tick(), TICK_MS);
    if (typeof this.s.timer === "object" && "unref" in this.s.timer) {
      (this.s.timer as { unref: () => void }).unref();
    }
  }

  // ---------------------------------------------------------------------------
  // Read models for the console
  // ---------------------------------------------------------------------------

  overview(windowMinutes = 60) {
    const now = Date.now();
    const cutoff = now - windowMinutes * 60_000;
    const recs = this.s.requests.filter((r) => r.ts >= cutoff);
    const lats = recs.map((r) => r.latencyMs).sort((a, b) => a - b);
    const ttfts = recs.filter((r) => r.ttftMs != null).map((r) => r.ttftMs as number).sort((a, b) => a - b);
    const ok = recs.filter((r) => r.status < 400).length;
    const err = recs.length - ok;

    const byStatus: Record<string, number> = {};
    const byModel: Record<string, { total: number; err: number }> = {};
    const byProvider: Record<string, { total: number; err: number }> = {};
    for (const r of recs) {
      byStatus[String(r.status)] = (byStatus[String(r.status)] ?? 0) + 1;
      const m = (byModel[r.model] ??= { total: 0, err: 0 });
      m.total++;
      if (r.status >= 400) m.err++;
      const p = (byProvider[r.provider] ??= { total: 0, err: 0 });
      p.total++;
      if (r.status >= 400) p.err++;
    }

    const providerErrors: Record<string, Record<string, number>> = {};
    for (const [k, v] of this.s.providerErrors) {
      const [provider, code] = k.split("|");
      (providerErrors[provider] ??= {})[code] = v;
    }

    const deployments = this.s.deployments.map((d) => {
      const b = this.breaker(d.id);
      return {
        id: d.id,
        alias: d.alias,
        provider: d.provider,
        apiBase: d.apiBase,
        enabled: d.enabled,
        state: b.state,
        status: b.state === "closed" ? "healthy" : b.state === "half_open" ? "recovering" : "unhealthy",
        lastError: b.lastError,
      };
    });
    const states = deployments.map((d) => d.state);
    const overall =
      states.every((st) => st === "open")
        ? "unhealthy"
        : states.some((st) => st === "open")
          ? "degraded"
          : "healthy";

    return {
      mode: "demo" as const,
      generatedAt: now,
      configVersion: `v${this.s.configVersion}`,
      uptimeSeconds: Math.round((now - this.s.startedAt) / 1000),
      kpis: {
        total: recs.length,
        ok,
        err,
        successRate: recs.length ? ok / recs.length : 1,
        p50: Math.round(quantile(lats, 0.5)),
        p95: Math.round(quantile(lats, 0.95)),
        p99: Math.round(quantile(lats, 0.99)),
        ttftP50: Math.round(quantile(ttfts, 0.5)),
        ttftP95: Math.round(quantile(ttfts, 0.95)),
        tokensIn: recs.reduce((a, r) => a + r.inputTokens, 0),
        tokensOut: recs.reduce((a, r) => a + r.outputTokens, 0),
        activeStreams: this.s.activeStreams,
        concurrent: this.s.concurrent,
        streamRequests: recs.filter((r) => r.stream).length,
      },
      series: this.s.history.slice(-windowMinutes),
      byStatus,
      byModel,
      byProvider,
      providerErrors,
      deployments,
      overallHealth: overall,
      recent: this.s.requests.slice(-10).reverse(),
      events: this.s.events.slice(-14).reverse(),
    };
  }

  deploymentList() {
    const now = Date.now();
    const cutoff = now - 60 * 60_000;
    const recs = this.s.requests.filter((r) => r.ts >= cutoff);
    return this.s.deployments.map((d) => {
      const own = recs.filter((r) => r.deployment === d.id);
      const lats = own.map((r) => r.latencyMs).sort((a, b) => a - b);
      return {
        ...d,
        state: this.breaker(d.id).state,
        breakerFailures: this.breaker(d.id).failures,
        lastError: this.breaker(d.id).lastError,
        stats: {
          total: own.length,
          err: own.filter((r) => r.status >= 400).length,
          p95: Math.round(quantile(lats, 0.95)),
          avgLatency: own.length ? Math.round(own.reduce((a, r) => a + r.latencyMs, 0) / own.length) : 0,
        },
      };
    });
  }

  keyList() {
    return this.s.keys.map((k) => ({ ...k }));
  }

  routerSettings() {
    return {
      router: { ...this.s.router },
      litellm: { ...this.s.litellm },
      general: { ...this.s.general },
      aliases: [...new Set(this.s.deployments.map((d) => d.alias))],
    };
  }

  requestLog(filters: {
    status?: string;
    model?: string;
    provider?: string;
    stream?: string;
    q?: string;
    limit?: number;
    offset?: number;
  }) {
    let data = [...this.s.requests].reverse();
    if (filters.status && filters.status !== "all") data = data.filter((r) => String(r.status) === filters.status);
    if (filters.model && filters.model !== "all") data = data.filter((r) => r.model === filters.model);
    if (filters.provider && filters.provider !== "all") data = data.filter((r) => r.provider === filters.provider);
    if (filters.stream === "true") data = data.filter((r) => r.stream);
    if (filters.stream === "false") data = data.filter((r) => !r.stream);
    if (filters.q) data = data.filter((r) => r.requestId.includes(filters.q!) || r.deployment.includes(filters.q!));
    const total = data.length;
    const limit = Math.min(filters.limit ?? 100, 500);
    const offset = filters.offset ?? 0;
    return { total, data: data.slice(offset, offset + limit) };
  }

  events(limit = 50) {
    return this.s.events.slice(-limit).reverse();
  }

  configDescribe(): ConfigSnapshot {
    return {
      version: `v${this.s.configVersion}`,
      source: this.s.configSource,
      model_list: this.s.deployments.map((d) => ({
        model_name: d.alias,
        upstream_model: d.upstreamModel,
        provider: d.provider,
        api_base: d.apiBase,
        api_key: d.apiKeyMasked,
        priority: d.priority,
        weight: d.weight,
      })),
      litellm_settings: { ...this.s.litellm },
      router_settings: { ...this.s.router, fallbacks: this.s.router.fallbacks.map((f) => ({ ...f })) },
      general_settings: {
        master_key: this.s.general.master_key_set ? "**********" : null,
        virtual_keys: this.s.keys.map((k) => ({
          key_name: k.name,
          key_value: "**********",
          models_allowed: k.modelsAllowed ?? [],
          admin: k.admin,
          expires_at: k.expiresAt,
          disabled: k.disabled,
        })),
        max_concurrent_requests: this.s.general.max_concurrent_requests,
        default_max_tokens: this.s.general.default_max_tokens,
        allow_anonymous: this.s.general.allow_anonymous,
      },
      database: { ...this.s.database },
    };
  }

  /** Render metrics in the gateway's Prometheus text exposition format. */
  renderPrometheus(): string {
    const P = "llm_gateway";
    const lines: string[] = [];
    lines.push(`# HELP ${P}_requests_total Total requests served by the gateway.`);
    lines.push(`# TYPE ${P}_requests_total counter`);
    for (const key of [...this.s.requestsTotal.keys()].sort()) {
      const [model, provider, status] = key.split("|");
      lines.push(`${P}_requests_total{model="${model}",provider="${provider}",status="${status}"} ${this.s.requestsTotal.get(key)}`);
    }
    lines.push(`# HELP ${P}_request_duration_seconds End-to-end request latency.`);
    lines.push(`# TYPE ${P}_request_duration_seconds histogram`);
    for (const model of [...this.s.latency.keys()].sort()) {
      lines.push(...histRender(`${P}_request_duration_seconds`, this.s.latency.get(model)!, LATENCY_BUCKETS, `model="${model}"`));
    }
    lines.push(`# HELP ${P}_time_to_first_token_seconds Time to first streamed token.`);
    lines.push(`# TYPE ${P}_time_to_first_token_seconds histogram`);
    for (const provider of [...this.s.ttft.keys()].sort()) {
      lines.push(...histRender(`${P}_time_to_first_token_seconds`, this.s.ttft.get(provider)!, TTFT_BUCKETS, `provider="${provider}"`));
    }
    lines.push(`# HELP ${P}_tokens_total Token usage by kind.`);
    lines.push(`# TYPE ${P}_tokens_total counter`);
    for (const key of [...this.s.tokens.keys()].sort()) {
      const [model, kind] = key.split("|");
      lines.push(`${P}_tokens_total{model="${model}",kind="${kind}"} ${this.s.tokens.get(key)}`);
    }
    lines.push(`# HELP ${P}_provider_errors_total Normalized upstream provider errors.`);
    lines.push(`# TYPE ${P}_provider_errors_total counter`);
    for (const key of [...this.s.providerErrors.keys()].sort()) {
      const [provider, code] = key.split("|");
      lines.push(`${P}_provider_errors_total{provider="${provider}",code="${code}"} ${this.s.providerErrors.get(key)}`);
    }
    lines.push(`# HELP ${P}_active_streams Currently open streaming connections.`);
    lines.push(`# TYPE ${P}_active_streams gauge`);
    lines.push(`${P}_active_streams ${this.s.activeStreams}`);
    lines.push(`# HELP ${P}_concurrent_requests In-flight requests.`);
    lines.push(`# TYPE ${P}_concurrent_requests gauge`);
    lines.push(`${P}_concurrent_requests ${this.s.concurrent}`);
    lines.push(`# HELP ${P}_config_reloads_total Configuration reload attempts.`);
    lines.push(`# TYPE ${P}_config_reloads_total counter`);
    lines.push(`${P}_config_reloads_total{outcome="success"} ${this.s.reloads.success}`);
    lines.push(`${P}_config_reloads_total{outcome="failure"} ${this.s.reloads.failure}`);
    return lines.join("\n") + "\n";
  }

  healthReport() {
    const deployments = this.s.deployments.map((d) => {
      const b = this.breaker(d.id);
      const entry: Record<string, unknown> = { state: b.state };
      entry.status = b.state === "closed" ? "healthy" : b.state === "half_open" ? "recovering" : "unhealthy";
      if (b.lastError) entry.last_error = b.lastError;
      return [d.id, entry];
    });
    const states = deployments.map(([, e]) => (e as { state: string }).state);
    const status = states.every((s) => s === "open") ? "unhealthy" : states.some((s) => s === "open") ? "degraded" : "healthy";
    return {
      status,
      deployments: Object.fromEntries(deployments),
      models: new Set(this.s.deployments.map((d) => d.alias)).size,
      deployment_states: Object.fromEntries(deployments.map(([id, e]) => [id, (e as { state: string }).state])),
      uptime_seconds: Math.round((Date.now() - this.s.startedAt) / 1000),
      config_version: `v${this.s.configVersion}`,
    };
  }

  yaml() {
    return this.s.yaml;
  }

  /** Minimal YAML sanity checks for the demo config editor. */
  validateYaml(text: string): YamlError[] {
    const errors: YamlError[] = [];
    const lines = text.split("\n");
    lines.forEach((line, i) => {
      const no = i + 1;
      if (line.includes("\t")) errors.push({ line: no, message: "tab character found — YAML requires spaces for indentation" });
      if (/^\s*-\s+.*:\s*$/.test(line)) errors.push({ line: no, message: "list item ends with a bare 'key:' — missing value" });
      const quotes = line.match(/"/g)?.length ?? 0;
      if (quotes % 2 !== 0) errors.push({ line: no, message: "unbalanced double quote" });
      if (/:.*:\s/.test(line) && !line.trimStart().startsWith("#") && !line.includes("http") && !line.includes(":[")) {
        // heuristic: two unquoted `key: value: value` pairs on one line
        if (!/^[\w-]+:\s*[\w./:-]+$/.test(line.trim()) && !line.trim().startsWith("-") && /:\s.+:/.test(line)) {
          errors.push({ line: no, message: "mapping values are not allowed here" });
        }
      }
    });
    const required = ["model_list:", "litellm_settings:", "router_settings:", "general_settings:"];
    for (const req of required) {
      if (!text.includes(req)) errors.push({ line: 0, message: `missing required top-level section '${req.replace(":", "")}'` });
    }
    return errors;
  }

  // ---------------------------------------------------------------------------
  // Mutations (demo management plane)
  // ---------------------------------------------------------------------------

  addDeployment(input: {
    alias: string;
    provider: ProviderType;
    upstreamModel: string;
    apiBase: string;
    priority?: number;
    weight?: number;
    timeout?: number;
    verify?: boolean;
  }): { ok: boolean; error?: string } {
    if (!input.alias.trim()) return { ok: false, error: "model_name (alias) is required" };
    if (!input.upstreamModel.trim()) return { ok: false, error: "upstream model is required" };
    if (!/^https?:\/\/.+/.test(input.apiBase)) return { ok: false, error: "api_base must be a valid http(s) URL" };
    if (input.timeout != null && (input.timeout < 1 || input.timeout > 600)) return { ok: false, error: "timeout must be between 1 and 600 seconds" };
    const id = `${input.provider}/${input.upstreamModel}`;
    if (this.s.deployments.some((d) => d.id === id && d.alias === input.alias)) {
      return { ok: false, error: `deployment '${id}' already exists for alias '${input.alias}'` };
    }
    this.s.deployments.push({
      id,
      alias: input.alias,
      provider: input.provider,
      upstreamModel: input.upstreamModel,
      apiBase: input.apiBase,
      apiKeyMasked: "**********",
      priority: input.priority ?? 0,
      weight: input.weight ?? 1,
      timeout: input.timeout ?? this.s.litellm.request_timeout,
      verify: input.verify ?? true,
      headers: input.provider === "anthropic" ? { "anthropic-version": "2023-06-01" } : {},
      enabled: true,
    });
    this.pushEvent(Date.now(), "deployment_added", "info", `Deployment ${id} added for alias '${input.alias}'`);
    return { ok: true };
  }

  updateDeployment(id: string, patch: Partial<Deployment>): { ok: boolean; error?: string } {
    const d = this.s.deployments.find((x) => x.id === id);
    if (!d) return { ok: false, error: "deployment not found" };
    if (patch.priority != null) d.priority = patch.priority;
    if (patch.weight != null) d.weight = Math.max(patch.weight, 0);
    if (patch.timeout != null) {
      if (patch.timeout < 1 || patch.timeout > 600) return { ok: false, error: "timeout must be between 1 and 600 seconds" };
      d.timeout = patch.timeout;
    }
    if (patch.verify != null) d.verify = patch.verify;
    if (patch.enabled != null) d.enabled = patch.enabled;
    if (patch.apiBase != null) {
      if (!/^https?:\/\/.+/.test(patch.apiBase)) return { ok: false, error: "api_base must be a valid http(s) URL" };
      d.apiBase = patch.apiBase;
    }
    return { ok: true };
  }

  deleteDeployment(id: string): { ok: boolean; error?: string } {
    const idx = this.s.deployments.findIndex((x) => x.id === id);
    if (idx < 0) return { ok: false, error: "deployment not found" };
    const alias = this.s.deployments[idx].alias;
    if (!this.s.deployments.some((d) => d.alias === alias && d.id !== id)) {
      return { ok: false, error: `cannot delete the last deployment of alias '${alias}'` };
    }
    this.s.deployments.splice(idx, 1);
    this.s.breakers.delete(id);
    this.pushEvent(Date.now(), "deployment_removed", "info", `Deployment ${id} removed`);
    return { ok: true };
  }

  createKey(input: { name: string; modelsAllowed: string[] | null; admin: boolean; expiresAt: string | null }):
    { ok: boolean; token?: string; error?: string } {
    if (!input.name.trim()) return { ok: false, error: "key name is required" };
    if (!/^[\w.-]+$/.test(input.name.trim())) return { ok: false, error: "key name may only contain letters, digits, '.', '_' and '-'" };
    if (this.s.keys.some((k) => k.name === input.name.trim())) return { ok: false, error: `a key named '${input.name}' already exists` };
    if (input.expiresAt && Number.isNaN(Date.parse(input.expiresAt))) return { ok: false, error: "expires_at must be an ISO date" };
    let raw = "sk-vk-";
    for (let i = 0; i < 24; i++) raw += "0123456789abcdef"[Math.floor(Math.random() * 16)];
    const key: VirtualKey = {
      id: `k-${Date.now().toString(36)}${Math.floor(Math.random() * 1e4).toString(36)}`,
      name: input.name.trim(),
      tokenPreview: `sk-vk-…${raw.slice(-4)}`,
      modelsAllowed: input.modelsAllowed && input.modelsAllowed.length > 0 ? input.modelsAllowed : null,
      admin: input.admin,
      expiresAt: input.expiresAt || null,
      disabled: false,
      createdAt: Date.now(),
      requestCount: 0,
      tokensIn: 0,
      tokensOut: 0,
    };
    this.s.keys.push(key);
    this.pushEvent(Date.now(), "key_created", "info", `Virtual key '${key.name}' created (${key.admin ? "admin" : "scoped"}${key.modelsAllowed ? `, models: ${key.modelsAllowed.join(", ")}` : ", all models"})`);
    return { ok: true, token: raw };
  }

  updateKey(id: string, patch: { disabled?: boolean }): { ok: boolean; error?: string } {
    const k = this.s.keys.find((x) => x.id === id);
    if (!k) return { ok: false, error: "key not found" };
    if (patch.disabled != null) {
      k.disabled = patch.disabled;
      this.pushEvent(Date.now(), patch.disabled ? "key_revoked" : "key_enabled", patch.disabled ? "warning" : "info", `Virtual key '${k.name}' ${patch.disabled ? "revoked" : "re-enabled"}`);
    }
    return { ok: true };
  }

  deleteKey(id: string): { ok: boolean; error?: string } {
    const idx = this.s.keys.findIndex((x) => x.id === id);
    if (idx < 0) return { ok: false, error: "key not found" };
    const [k] = this.s.keys.splice(idx, 1);
    this.pushEvent(Date.now(), "key_deleted", "warning", `Virtual key '${k.name}' deleted`);
    return { ok: true };
  }

  updateRouter(patch: { router?: Partial<RouterSettings>; litellm?: Partial<LiteLLMSettings>; general?: Partial<GeneralSettings> }):
    { ok: boolean; error?: string } {
    if (patch.router) {
      const r = patch.router;
      if (r.routing_strategy != null) this.s.router.routing_strategy = r.routing_strategy;
      if (r.num_retries != null) {
        if (r.num_retries < 0 || r.num_retries > 10) return { ok: false, error: "num_retries must be between 0 and 10" };
        this.s.router.num_retries = r.num_retries;
      }
      if (r.allowed_fails != null) {
        if (r.allowed_fails < 1 || r.allowed_fails > 20) return { ok: false, error: "allowed_fails must be between 1 and 20" };
        this.s.router.allowed_fails = r.allowed_fails;
      }
      if (r.cooldown_time != null) {
        if (r.cooldown_time < 0.5 || r.cooldown_time > 300) return { ok: false, error: "cooldown_time must be between 0.5 and 300 seconds" };
        this.s.router.cooldown_time = r.cooldown_time;
      }
      if (r.fallbacks != null) this.s.router.fallbacks = r.fallbacks;
    }
    if (patch.litellm) {
      const l = patch.litellm;
      if (l.drop_params != null) this.s.litellm.drop_params = l.drop_params;
      if (l.request_timeout != null) {
        if (l.request_timeout < 1 || l.request_timeout > 600) return { ok: false, error: "request_timeout must be between 1 and 600 seconds" };
        this.s.litellm.request_timeout = l.request_timeout;
      }
      if (l.num_retries != null) this.s.litellm.num_retries = l.num_retries;
    }
    if (patch.general) {
      const g = patch.general;
      if (g.max_concurrent_requests != null) {
        if (g.max_concurrent_requests < 1 || g.max_concurrent_requests > 10000) return { ok: false, error: "max_concurrent_requests must be between 1 and 10000" };
        this.s.general.max_concurrent_requests = g.max_concurrent_requests;
      }
      if (g.default_max_tokens != null) this.s.general.default_max_tokens = g.default_max_tokens;
      if (g.allow_anonymous != null) this.s.general.allow_anonymous = g.allow_anonymous;
    }
    return { ok: true };
  }

  setYaml(text: string): { ok: boolean; errors?: YamlError[] } {
    const errors = this.validateYaml(text);
    if (errors.length > 0) return { ok: false, errors };
    this.s.yaml = text;
    return { ok: true };
  }

  /** Atomic hot-reload semantics: build a new snapshot, then swap + bump version. */
  reload(): { ok: boolean; version?: string; models?: number; error?: string } {
    const errors = this.validateYaml(this.s.yaml);
    if (errors.length > 0) {
      this.s.reloads.failure++;
      this.pushEvent(Date.now(), "reload_failure", "error", `Configuration reload failed: ${errors[0].message}`);
      return { ok: false, error: `configuration reload failed: ${errors[0].message} (line ${errors[0].line})` };
    }
    this.s.configVersion++;
    this.s.reloads.success++;
    this.pushEvent(Date.now(), "reload_success", "info", `Configuration reloaded from litellm.yaml (snapshot v${this.s.configVersion})`);
    return { ok: true, version: `v${this.s.configVersion}`, models: new Set(this.s.deployments.map((d) => d.alias)).size };
  }

  // --- chaos actions -----------------------------------------------------------

  tripBreaker(id: string): { ok: boolean; error?: string } {
    const b = this.breaker(id);
    b.state = "open";
    b.openedAt = Date.now();
    b.failures = this.s.router.allowed_fails;
    b.lastError = "simulated upstream outage (chaos action)";
    this.pushEvent(Date.now(), "breaker_open", "warning", `Circuit breaker manually opened for ${id}`);
    return { ok: true };
  }

  recoverBreaker(id: string): { ok: boolean; error?: string } {
    const b = this.breaker(id);
    b.state = "closed";
    b.failures = 0;
    b.lastError = null;
    b.openedAt = null;
    this.pushEvent(Date.now(), "breaker_recovered", "info", `Circuit breaker manually closed for ${id}`);
    return { ok: true };
  }

  generateBurst(count = 60): void {
    const now = Date.now();
    for (let i = 0; i < count; i++) this.simulateOne(now - Math.round(rnd(0, TICK_MS * 4)), 0.05, true);
    this.pushEvent(now, "burst", "info", `Load burst of ${count} requests injected`);
  }

  reset(): void {
    const yaml = this.s.yaml;
    const masterKey = this.s.masterKey;
    this.s = createState();
    this.s.yaml = yaml;
    this.s.masterKey = masterKey;
    this.backfill();
  }

  verifyMasterKey(candidate: string): boolean {
    return candidate === this.s.masterKey;
  }
}

// Singleton that survives dev-server hot reloads (key bumps when the engine
// shape changes so a fresh instance is built from the current code).
const g = globalThis as unknown as { __gwSimV2?: GatewaySim };
export const sim: GatewaySim = g.__gwSimV2 ?? (g.__gwSimV2 = new GatewaySim());
