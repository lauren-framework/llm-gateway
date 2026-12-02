/**
 * Console session helpers.
 *
 * The session cookie holds the connection mode (`demo` | `live`) and, for
 * live mode, the gateway base URL and the master key. The key stays in an
 * httpOnly cookie so it never reaches client-side JavaScript; API routes
 * read it server-side to authenticate against the real gateway.
 */
import { cookies } from "next/headers";
import type { ConsoleMode } from "./sim/types";

export const SESSION_COOKIE = "gw_admin_session";

export interface Session {
  mode: ConsoleMode;
  base: string | null;
  key: string | null;
  connectedAt: number;
}

export function encodeSession(session: Session): string {
  return Buffer.from(JSON.stringify(session), "utf8").toString("base64url");
}

export function decodeSession(raw: string): Session | null {
  try {
    const parsed = JSON.parse(Buffer.from(raw, "base64url").toString("utf8")) as Session;
    if (parsed.mode !== "demo" && parsed.mode !== "live") return null;
    return parsed;
  } catch {
    return null;
  }
}

export async function getSession(): Promise<Session | null> {
  const store = await cookies();
  const raw = store.get(SESSION_COOKIE)?.value;
  if (!raw) return null;
  return decodeSession(raw);
}

export interface GatewayFetchResult {
  ok: boolean;
  status: number;
  body: string;
  error?: string;
}

/** Authenticated fetch against the configured live gateway. */
export async function gatewayFetch(
  session: Session,
  path: string,
  init?: RequestInit,
): Promise<GatewayFetchResult> {
  if (!session.base) return { ok: false, status: 0, body: "", error: "no gateway base URL configured" };
  const base = session.base.replace(/\/+$/, "");
  try {
    const headers = new Headers(init?.headers);
    if (session.key) headers.set("Authorization", `Bearer ${session.key}`);
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    const res = await fetch(`${base}${path}`, { ...init, headers, signal: controller.signal, cache: "no-store" });
    clearTimeout(timeout);
    const body = await res.text();
    return { ok: res.ok, status: res.status, body };
  } catch (error) {
    return {
      ok: false,
      status: 0,
      body: "",
      error: error instanceof Error ? error.message : "gateway request failed",
    };
  }
}
