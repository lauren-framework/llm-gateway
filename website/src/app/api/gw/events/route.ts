import { NextResponse } from "next/server";
import { getSession } from "@/lib/session";
import { sim } from "@/lib/sim/engine";

export const dynamic = "force-dynamic";

/** Operational event feed (failovers, breaker transitions, reloads, key changes). */
export async function GET(request: Request) {
  const session = await getSession();
  if (!session) return NextResponse.json({ error: "not connected" }, { status: 401 });
  if (session.mode === "live") {
    return NextResponse.json({ mode: "live", data: [] });
  }
  const url = new URL(request.url);
  const limit = Math.min(Number(url.searchParams.get("limit") ?? 50) || 50, 200);
  return NextResponse.json({ mode: "demo", data: sim.events(limit) });
}
