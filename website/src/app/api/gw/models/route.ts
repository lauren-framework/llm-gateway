import { NextResponse } from "next/server";
import { getSession } from "@/lib/session";
import { sim } from "@/lib/sim/engine";
import type { ProviderType } from "@/lib/sim/types";

export const dynamic = "force-dynamic";

const PROVIDERS: ProviderType[] = ["anthropic", "openai", "openai_compatible"];

/** Deployments with rolling-window stats. Demo mode only (live gateways expose config, not a CRUD plane). */
export async function GET() {
  const session = await getSession();
  if (!session) return NextResponse.json({ error: "not connected" }, { status: 401 });
  if (session.mode === "live") {
    return NextResponse.json({ mode: "live", data: [], readonly: true });
  }
  return NextResponse.json({ mode: "demo", data: sim.deploymentList(), readonly: false });
}

export async function POST(request: Request) {
  const session = await getSession();
  if (!session) return NextResponse.json({ error: "not connected" }, { status: 401 });
  if (session.mode === "live") {
    return NextResponse.json(
      { ok: false, error: "The live gateway v1.0.0 is configured via YAML — edit litellm.yaml and use POST /config/reload." },
      { status: 409 },
    );
  }
  let body: {
    alias?: string;
    provider?: string;
    upstreamModel?: string;
    apiBase?: string;
    priority?: number;
    weight?: number;
    timeout?: number;
    verify?: boolean;
  };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ ok: false, error: "invalid JSON body" }, { status: 400 });
  }
  const provider = PROVIDERS.includes(body.provider as ProviderType)
    ? (body.provider as ProviderType)
    : null;
  if (!provider) return NextResponse.json({ ok: false, error: "provider must be anthropic, openai or openai_compatible" }, { status: 400 });
  const result = sim.addDeployment({
    alias: body.alias ?? "",
    provider,
    upstreamModel: body.upstreamModel ?? "",
    apiBase: body.apiBase ?? "",
    priority: body.priority,
    weight: body.weight,
    timeout: body.timeout,
    verify: body.verify,
  });
  if (!result.ok) return NextResponse.json(result, { status: 400 });
  return NextResponse.json(result, { status: 201 });
}
