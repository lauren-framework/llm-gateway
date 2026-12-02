/**
 * Minimal Prometheus text-exposition parser.
 *
 * Live mode: the console reads the real gateway's `/metrics` endpoint and
 * parses the `llm_gateway_*` families into the same shape the demo engine
 * produces, so every view renders identically in both modes.
 */

export interface ParsedMetrics {
  requests: { model: string; provider: string; status: string; count: number }[];
  tokens: { model: string; kind: string; count: number }[];
  providerErrors: { provider: string; code: string; count: number }[];
  latency: { model: string; count: number; avgMs: number }[];
  ttft: { provider: string; count: number; avgMs: number }[];
  gauges: {
    activeStreams: number;
    concurrent: number;
    reloadsSuccess: number;
    reloadsFailure: number;
  };
}

const SAMPLE_RE = /^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{([^}]*)\})?\s+(-?[\d.eE+]+|NaN|\+Inf|-Inf)$/;

function parseLabels(raw: string | undefined): Record<string, string> {
  const out: Record<string, string> = {};
  if (!raw) return out;
  const re = /([a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*"((?:[^"\\]|\\.)*)"/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(raw)) !== null) {
    out[m[1]] = m[2].replace(/\\"/g, '"').replace(/\\\\/g, "\\").replace(/\\n/g, "\n");
  }
  return out;
}

export function parsePrometheus(text: string): ParsedMetrics {
  const result: ParsedMetrics = {
    requests: [],
    tokens: [],
    providerErrors: [],
    latency: [],
    ttft: [],
    gauges: { activeStreams: 0, concurrent: 0, reloadsSuccess: 0, reloadsFailure: 0 },
  };
  const latencyAgg = new Map<string, { count: number; sum: number }>();
  const ttftAgg = new Map<string, { count: number; sum: number }>();

  for (const rawLine of text.split("\n")) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#")) continue;
    const m = SAMPLE_RE.exec(line);
    if (!m) continue;
    const metric = m[1];
    const labels = parseLabels(m[2]);
    const value = Number(m[3]);
    if (Number.isNaN(value)) continue;

    if (metric === "llm_gateway_requests_total") {
      result.requests.push({
        model: labels.model ?? "?",
        provider: labels.provider ?? "?",
        status: labels.status ?? "?",
        count: value,
      });
    } else if (metric === "llm_gateway_tokens_total") {
      result.tokens.push({ model: labels.model ?? "?", kind: labels.kind ?? "?", count: value });
    } else if (metric === "llm_gateway_provider_errors_total") {
      result.providerErrors.push({ provider: labels.provider ?? "?", code: labels.code ?? "?", count: value });
    } else if (metric === "llm_gateway_request_duration_seconds_count") {
      const key = labels.model ?? "?";
      const agg = latencyAgg.get(key) ?? { count: 0, sum: 0 };
      agg.count = value;
      latencyAgg.set(key, agg);
    } else if (metric === "llm_gateway_request_duration_seconds_sum") {
      const key = labels.model ?? "?";
      const agg = latencyAgg.get(key) ?? { count: 0, sum: 0 };
      agg.sum = value;
      latencyAgg.set(key, agg);
    } else if (metric === "llm_gateway_time_to_first_token_seconds_count") {
      const key = labels.provider ?? "?";
      const agg = ttftAgg.get(key) ?? { count: 0, sum: 0 };
      agg.count = value;
      ttftAgg.set(key, agg);
    } else if (metric === "llm_gateway_time_to_first_token_seconds_sum") {
      const key = labels.provider ?? "?";
      const agg = ttftAgg.get(key) ?? { count: 0, sum: 0 };
      agg.sum = value;
      ttftAgg.set(key, agg);
    } else if (metric === "llm_gateway_active_streams") {
      result.gauges.activeStreams = value;
    } else if (metric === "llm_gateway_concurrent_requests") {
      result.gauges.concurrent = value;
    } else if (metric === "llm_gateway_config_reloads_total") {
      if (labels.outcome === "success") result.gauges.reloadsSuccess = value;
      if (labels.outcome === "failure") result.gauges.reloadsFailure = value;
    }
  }

  result.latency = [...latencyAgg.entries()]
    .map(([model, a]) => ({
      model,
      count: a.count,
      avgMs: a.count > 0 ? Math.round((a.sum / a.count) * 1000) : 0,
    }))
    .sort((a, b) => a.model.localeCompare(b.model));
  result.ttft = [...ttftAgg.entries()]
    .map(([provider, a]) => ({
      provider,
      count: a.count,
      avgMs: a.count > 0 ? Math.round((a.sum / a.count) * 1000) : 0,
    }))
    .sort((a, b) => a.provider.localeCompare(b.provider));
  return result;
}
