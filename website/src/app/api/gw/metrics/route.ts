import { NextResponse } from "next/server";
import { getSession, gatewayFetch } from "@/lib/session";
import { sim } from "@/lib/sim/engine";
import { parsePrometheus } from "@/lib/prometheus";

export const dynamic = "force-dynamic";

/** Prometheus metrics: raw exposition text plus a parsed summary. */
export async function GET() {
  const session = await getSession();
  if (!session) return NextResponse.json({ error: "not connected" }, { status: 401 });

  if (session.mode === "demo") {
    const text = sim.renderPrometheus();
    return NextResponse.json({ mode: "demo", text, parsed: parsePrometheus(text) });
  }

  const res = await gatewayFetch(session, "/metrics");
  if (!res.ok) {
    return NextResponse.json(
      { error: `gateway metrics unavailable: ${res.error ?? `HTTP ${res.status}`}` },
      { status: 502 },
    );
  }
  return NextResponse.json({ mode: "live", text: res.body, parsed: parsePrometheus(res.body) });
}
