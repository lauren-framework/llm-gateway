import { NextResponse } from "next/server";
import { getSession } from "@/lib/session";
import { sim } from "@/lib/sim/engine";

export const dynamic = "force-dynamic";

/** Virtual keys (metadata only — key material is shown exactly once at creation). */
export async function GET() {
  const session = await getSession();
  if (!session) return NextResponse.json({ error: "not connected" }, { status: 401 });
  if (session.mode === "live") {
    return NextResponse.json({ mode: "live", data: [], readonly: true });
  }
  return NextResponse.json({ mode: "demo", data: sim.keyList(), readonly: false });
}

export async function POST(request: Request) {
  const session = await getSession();
  if (!session) return NextResponse.json({ error: "not connected" }, { status: 401 });
  if (session.mode === "live") {
    return NextResponse.json(
      { ok: false, error: "Not available on a live gateway — declare keys in general_settings.virtual_keys and reload." },
      { status: 409 },
    );
  }
  let body: { name?: string; modelsAllowed?: string[] | null; admin?: boolean; expiresAt?: string | null };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ ok: false, error: "invalid JSON body" }, { status: 400 });
  }
  const result = sim.createKey({
    name: body.name ?? "",
    modelsAllowed: body.modelsAllowed ?? null,
    admin: body.admin ?? false,
    expiresAt: body.expiresAt ?? null,
  });
  return NextResponse.json(result, { status: result.ok ? 201 : 400 });
}
