import { NextResponse } from "next/server";
import { getSession, gatewayFetch } from "@/lib/session";
import { sim } from "@/lib/sim/engine";

export const dynamic = "force-dynamic";

/** Aggregate health report (mirrors the gateway `GET /health`). */
export async function GET() {
  const session = await getSession();
  if (!session) return NextResponse.json({ error: "not connected" }, { status: 401 });

  if (session.mode === "demo") {
    return NextResponse.json({ mode: "demo", readonly: false, ...sim.healthReport() });
  }

  const res = await gatewayFetch(session, "/health");
  const body = safeParse(res.body);
  if (!res.ok || !body) {
    return NextResponse.json(
      { mode: "live", status: "unreachable", deployments: {}, error: res.error ?? `HTTP ${res.status}` },
      { status: 200 },
    );
  }
  return NextResponse.json({ mode: "live", readonly: true, ...(body as Record<string, unknown>) });
}

/** Demo chaos actions: trip or recover a deployment's circuit breaker, or inject load. */
export async function POST(request: Request) {
  const session = await getSession();
  if (!session) return NextResponse.json({ error: "not connected" }, { status: 401 });
  if (session.mode === "live") {
    return NextResponse.json(
      { ok: false, error: "Chaos actions are a demo-mode capability of the console." },
      { status: 409 },
    );
  }
  let body: { action?: string; deployment?: string; count?: number };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ ok: false, error: "invalid JSON body" }, { status: 400 });
  }
  let result: { ok: boolean; error?: string };
  switch (body.action) {
    case "trip":
      result = body.deployment ? sim.tripBreaker(body.deployment) : { ok: false, error: "deployment id required" };
      break;
    case "recover":
      result = body.deployment ? sim.recoverBreaker(body.deployment) : { ok: false, error: "deployment id required" };
      break;
    case "burst":
      sim.generateBurst(Math.min(Math.max(body.count ?? 60, 1), 500));
      result = { ok: true };
      break;
    case "liveliness":
    case "readiness":
      result = { ok: true };
      break;
    default:
      result = { ok: false, error: `unknown action '${body.action}'` };
  }
  return NextResponse.json(result, { status: result.ok ? 200 : 400 });
}

function safeParse(text: string): unknown | null {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}
