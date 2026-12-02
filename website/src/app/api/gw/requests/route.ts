import { NextResponse } from "next/server";
import { getSession, gatewayFetch } from "@/lib/session";
import { sim } from "@/lib/sim/engine";

export const dynamic = "force-dynamic";

/** Recent request records (operational metadata only). */
export async function GET(request: Request) {
  const session = await getSession();
  if (!session) return NextResponse.json({ error: "not connected" }, { status: 401 });

  const url = new URL(request.url);
  const filters = {
    status: url.searchParams.get("status") ?? undefined,
    model: url.searchParams.get("model") ?? undefined,
    provider: url.searchParams.get("provider") ?? undefined,
    stream: url.searchParams.get("stream") ?? undefined,
    q: url.searchParams.get("q") ?? undefined,
    limit: url.searchParams.get("limit") ? Number(url.searchParams.get("limit")) : undefined,
    offset: url.searchParams.get("offset") ? Number(url.searchParams.get("offset")) : undefined,
  };

  if (session.mode === "demo") {
    return NextResponse.json({ mode: "demo", persistent: true, ...sim.requestLog(filters) });
  }

  const res = await gatewayFetch(session, "/requests");
  if (!res.ok) {
    return NextResponse.json(
      { error: `gateway request log unavailable: ${res.error ?? `HTTP ${res.status}`}` },
      { status: 502 },
    );
  }
  try {
    const parsed = JSON.parse(res.body) as { data?: unknown[]; persistent?: boolean };
    return NextResponse.json({
      mode: "live",
      total: parsed.data?.length ?? 0,
      data: parsed.data ?? [],
      persistent: parsed.persistent ?? false,
    });
  } catch {
    return NextResponse.json({ mode: "live", total: 0, data: [], persistent: false });
  }
}
