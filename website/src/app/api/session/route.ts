import { NextResponse } from "next/server";
import { cookies } from "next/headers";
import { encodeSession, getSession, gatewayFetch, SESSION_COOKIE } from "@/lib/session";
import { sim } from "@/lib/sim/engine";

export const dynamic = "force-dynamic";

/** Current console session (never returns the master key). */
export async function GET() {
  const session = await getSession();
  if (!session) return NextResponse.json({ connected: false });
  return NextResponse.json({
    connected: true,
    mode: session.mode,
    base: session.base,
    connectedAt: session.connectedAt,
  });
}

/** Connect the console: demo mode (built-in simulation) or live gateway. */
export async function POST(request: Request) {
  let body: { mode?: string; gatewayUrl?: string; masterKey?: string };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ ok: false, error: "invalid JSON body" }, { status: 400 });
  }
  const mode = body.mode === "live" ? "live" : "demo";

  if (mode === "live") {
    const base = (body.gatewayUrl ?? "").trim().replace(/\/+$/, "");
    if (!/^https?:\/\/.+/.test(base)) {
      return NextResponse.json({ ok: false, error: "Gateway URL must be a valid http(s) URL" }, { status: 400 });
    }
    const masterKey = (body.masterKey ?? "").trim();
    if (!masterKey) {
      return NextResponse.json({ ok: false, error: "Master key is required for live gateways" }, { status: 400 });
    }
    const session = { mode: "live" as const, base, key: masterKey, connectedAt: Date.now() };
    const probe = await gatewayFetch(session, "/health");
    if (!probe.ok) {
      return NextResponse.json(
        {
          ok: false,
          error:
            probe.status === 0
              ? `Cannot reach gateway at ${base}: ${probe.error ?? "network error"}`
              : `Gateway rejected the master key (HTTP ${probe.status})`,
        },
        { status: 400 },
      );
    }
    const store = await cookies();
    store.set(SESSION_COOKIE, encodeSession(session), {
      httpOnly: true,
      sameSite: "lax",
      path: "/",
      maxAge: 60 * 60 * 8,
    });
    return NextResponse.json({ ok: true, mode, base, gatewayStatus: safeParse(probe.body) });
  }

  // Demo mode: the built-in simulation acts as the gateway. An explicit connect
  // (login, mode switch, "Reseed demo data") rebuilds the simulated state from
  // the seed config so every session starts from a known baseline.
  sim.reset();
  const session = { mode: "demo" as const, base: null, key: null, connectedAt: Date.now() };
  const store = await cookies();
  store.set(SESSION_COOKIE, encodeSession(session), {
    httpOnly: true,
    sameSite: "lax",
    path: "/",
    maxAge: 60 * 60 * 8,
  });
  return NextResponse.json({ ok: true, mode, base: null, gatewayStatus: sim.healthReport() });
}

/** Disconnect and clear the session. */
export async function DELETE() {
  const store = await cookies();
  store.delete(SESSION_COOKIE);
  return NextResponse.json({ ok: true });
}

function safeParse(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return { raw: text.slice(0, 500) };
  }
}
