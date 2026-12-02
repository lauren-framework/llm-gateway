import { NextResponse } from "next/server";
import { getSession, gatewayFetch } from "@/lib/session";
import { sim } from "@/lib/sim/engine";

export const dynamic = "force-dynamic";

/**
 * Configuration surface.
 *
 * GET: redacted snapshot (`GET /config` on the gateway) plus, in demo mode,
 * the YAML source text. PUT: validate + store YAML (demo). POST: hot reload —
 * proxied to the real gateway (`POST /config/reload`) in live mode.
 */
export async function GET() {
  const session = await getSession();
  if (!session) return NextResponse.json({ error: "not connected" }, { status: 401 });

  if (session.mode === "demo") {
    return NextResponse.json({
      mode: "demo",
      readonly: false,
      snapshot: sim.configDescribe(),
      yaml: sim.yaml(),
    });
  }

  const res = await gatewayFetch(session, "/config");
  if (!res.ok) {
    return NextResponse.json(
      { error: `gateway config unavailable: ${res.error ?? `HTTP ${res.status}`}` },
      { status: 502 },
    );
  }
  try {
    const snapshot = JSON.parse(res.body);
    return NextResponse.json({ mode: "live", readonly: true, snapshot, yaml: null });
  } catch {
    return NextResponse.json({ error: "gateway returned a non-JSON config body" }, { status: 502 });
  }
}

/** Store edited YAML (demo mode). */
export async function PUT(request: Request) {
  const session = await getSession();
  if (!session) return NextResponse.json({ error: "not connected" }, { status: 401 });
  if (session.mode === "live") {
    return NextResponse.json(
      { ok: false, error: "Not available over the console for a live gateway — edit the file on the gateway host, then POST /config/reload." },
      { status: 409 },
    );
  }
  let body: { yaml?: string };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ ok: false, error: "invalid JSON body" }, { status: 400 });
  }
  const result = sim.setYaml(body.yaml ?? "");
  return NextResponse.json(result, { status: result.ok ? 200 : 400 });
}

/** Hot reload. Demo mode: re-validate and bump the snapshot; live: proxy the gateway. */
export async function POST(request: Request) {
  const session = await getSession();
  if (!session) return NextResponse.json({ error: "not connected" }, { status: 401 });

  if (session.mode === "demo") {
    const result = sim.reload();
    return NextResponse.json(result, { status: result.ok ? 200 : 400 });
  }

  const res = await gatewayFetch(session, "/config/reload", { method: "POST" });
  if (!res.ok) {
    const detail = res.error ?? res.body.slice(0, 300) ?? "";
    return NextResponse.json(
      { ok: false, error: `reload failed: ${detail || `HTTP ${res.status}`}` },
      { status: 502 },
    );
  }
  try {
    return NextResponse.json({ ok: true, ...(JSON.parse(res.body) as Record<string, unknown>) });
  } catch {
    return NextResponse.json({ ok: true, status: "reloaded" });
  }
}
