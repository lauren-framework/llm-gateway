import { NextResponse } from "next/server";
import { getSession } from "@/lib/session";
import { sim } from "@/lib/sim/engine";
import type { Deployment } from "@/lib/sim/types";

export const dynamic = "force-dynamic";

export async function PATCH(request: Request, ctx: { params: Promise<{ id: string }> }) {
  const session = await getSession();
  if (!session) return NextResponse.json({ error: "not connected" }, { status: 401 });
  if (session.mode === "live") {
    return NextResponse.json(
      { ok: false, error: "Not available on a live gateway — edit litellm.yaml and reload." },
      { status: 409 },
    );
  }
  const { id } = await ctx.params;
  let body: Partial<Deployment>;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ ok: false, error: "invalid JSON body" }, { status: 400 });
  }
  const result = sim.updateDeployment(decodeURIComponent(id), body);
  return NextResponse.json(result, { status: result.ok ? 200 : 400 });
}

export async function DELETE(_request: Request, ctx: { params: Promise<{ id: string }> }) {
  const session = await getSession();
  if (!session) return NextResponse.json({ error: "not connected" }, { status: 401 });
  if (session.mode === "live") {
    return NextResponse.json(
      { ok: false, error: "Not available on a live gateway — edit litellm.yaml and reload." },
      { status: 409 },
    );
  }
  const { id } = await ctx.params;
  const result = sim.deleteDeployment(decodeURIComponent(id));
  return NextResponse.json(result, { status: result.ok ? 200 : 400 });
}
