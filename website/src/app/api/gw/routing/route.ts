import { NextResponse } from "next/server";
import { getSession } from "@/lib/session";
import { sim } from "@/lib/sim/engine";
import type { LiteLLMSettings, RouterSettings, GeneralSettings } from "@/lib/sim/types";

export const dynamic = "force-dynamic";

/** Router, retry and reliability settings. */
export async function GET() {
  const session = await getSession();
  if (!session) return NextResponse.json({ error: "not connected" }, { status: 401 });
  if (session.mode === "live") {
    return NextResponse.json({ mode: "live", readonly: true });
  }
  return NextResponse.json({ mode: "demo", readonly: false, ...sim.routerSettings() });
}

export async function PUT(request: Request) {
  const session = await getSession();
  if (!session) return NextResponse.json({ error: "not connected" }, { status: 401 });
  if (session.mode === "live") {
    return NextResponse.json(
      { ok: false, error: "Not available on a live gateway — edit router_settings in litellm.yaml and reload." },
      { status: 409 },
    );
  }
  let body: { router?: Partial<RouterSettings>; litellm?: Partial<LiteLLMSettings>; general?: Partial<GeneralSettings> };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ ok: false, error: "invalid JSON body" }, { status: 400 });
  }
  const result = sim.updateRouter(body);
  if (!result.ok) return NextResponse.json(result, { status: 400 });
  return NextResponse.json({ ok: true, ...sim.routerSettings() });
}
