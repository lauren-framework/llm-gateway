import { NextResponse } from "next/server";
import { getSession, gatewayFetch } from "@/lib/session";
import { sim } from "@/lib/sim/engine";
import { parsePrometheus } from "@/lib/prometheus";

export const dynamic = "force-dynamic";

/**
 * Dashboard aggregate. Demo mode: the simulation engine. Live mode: derived
 * from the real gateway's `/metrics` + `/health` (no history series exists
 * there, so charts show the current counter state).
 */
export async function GET() {
  const session = await getSession();
  if (!session) return NextResponse.json({ error: "not connected" }, { status: 401 });

  if (session.mode === "demo") {
    return NextResponse.json(sim.overview(60));
  }

  const [metricsRes, healthRes] = await Promise.all([
    gatewayFetch(session, "/metrics"),
    gatewayFetch(session, "/health"),
  ]);
  if (!metricsRes.ok) {
    return NextResponse.json(
      { error: `gateway metrics unavailable: ${metricsRes.error ?? `HTTP ${metricsRes.status}`}` },
      { status: 502 },
    );
  }
  const parsed = parsePrometheus(metricsRes.body);
  const health = safeParse(healthRes.body) as Record<string, unknown> | null;

  const byStatus: Record<string, number> = {};
  for (const r of parsed.requests) byStatus[r.status] = (byStatus[r.status] ?? 0) + r.count;
  const total = parsed.requests.reduce((a, r) => a + r.count, 0);
  const okCount = parsed.requests.filter((r) => r.status.startsWith("2")).reduce((a, r) => a + r.count, 0);
  const byModel: Record<string, { total: number; err: number }> = {};
  for (const r of parsed.requests) {
    const m = (byModel[r.model] ??= { total: 0, err: 0 });
    m.total += r.count;
    if (!r.status.startsWith("2")) m.err += r.count;
  }
  const byProvider: Record<string, { total: number; err: number }> = {};
  for (const r of parsed.requests) {
    const p = (byProvider[r.provider] ??= { total: 0, err: 0 });
    p.total += r.count;
    if (!r.status.startsWith("2")) p.err += r.count;
  }
  const providerErrors: Record<string, Record<string, number>> = {};
  for (const e of parsed.providerErrors) {
    (providerErrors[e.provider] ??= {})[e.code] = e.count;
  }

  const deployments: {
    id: string;
    alias?: string;
    provider?: string;
    state: string;
    status: string;
    lastError?: string | null;
  }[] = [];
  const rawDeployments = (health?.deployments ?? {}) as Record<string, Record<string, unknown>>;
  for (const [id, entry] of Object.entries(rawDeployments)) {
    deployments.push({
      id,
      provider: id.split("/")[0],
      state: String(entry.state ?? "closed"),
      status: String(entry.status ?? "healthy"),
      lastError: (entry.last_error as string) ?? null,
    });
  }

  return NextResponse.json({
    mode: "live",
    generatedAt: Date.now(),
    configVersion: health?.config_version ?? null,
    uptimeSeconds: health?.uptime_seconds ?? null,
    kpis: {
      total,
      ok: okCount,
      err: total - okCount,
      successRate: total ? okCount / total : 1,
      p50: null,
      p95: null,
      p99: null,
      ttftP50: null,
      ttftP95: null,
      tokensIn: parsed.tokens.filter((t) => t.kind === "input").reduce((a, t) => a + t.count, 0),
      tokensOut: parsed.tokens.filter((t) => t.kind === "output").reduce((a, t) => a + t.count, 0),
      activeStreams: parsed.gauges.activeStreams,
      concurrent: parsed.gauges.concurrent,
      streamRequests: null,
    },
    series: [],
    byStatus,
    byModel,
    byProvider,
    providerErrors,
    deployments,
    overallHealth: health?.status ?? "unknown",
    recent: [],
    events: [],
    metricsLatency: parsed.latency,
    metricsTtft: parsed.ttft,
  });
}

function safeParse(text: string): unknown | null {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}
