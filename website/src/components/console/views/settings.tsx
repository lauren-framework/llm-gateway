"use client";

/** Console settings: session, connection, appearance, demo data reset. */

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTheme } from "next-themes";
import { toast } from "sonner";
import { Cpu, FlaskConical, Info, Laptop, LogOut, Moon, MonitorSmartphone, RefreshCw, Sun, Wifi } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { api } from "@/lib/console-client";
import { EmptyState, SectionHeader } from "../widgets";

export function SettingsView({ session }: { session: { mode: "demo" | "live"; base: string | null; connectedAt?: number } }) {
  const router = useRouter();
  const qc = useQueryClient();
  const { theme, setTheme } = useTheme();
  const [liveOpen, setLiveOpen] = useState(false);
  const [gatewayUrl, setGatewayUrl] = useState("http://127.0.0.1:4000");
  const [masterKey, setMasterKey] = useState("");

  const switchMut = useMutation({
    mutationFn: (payload: { mode: "demo" | "live"; gatewayUrl?: string; masterKey?: string }) => api.connect(payload),
    onSuccess: (_r, payload) => {
      toast.success(payload.mode === "demo" ? "Switched to the demo gateway" : "Connected to the live gateway");
      setLiveOpen(false);
      setMasterKey("");
      qc.clear();
      router.refresh();
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Connection failed"),
  });

  const resetMut = useMutation({
    mutationFn: async () => {
      // Demo reset: disconnect + reconnect rebuilds the simulated state.
      await api.disconnect();
      return api.connect({ mode: "demo" });
    },
    onSuccess: () => {
      toast.success("Demo gateway reseeded");
      qc.clear();
      router.refresh();
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Reset failed"),
  });

  return (
    <div className="space-y-5">
      <SectionHeader title="Console settings" description="Connection, appearance and session" />

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="flex items-center gap-2 text-sm">
              <Cpu className="h-4 w-4" /> Session
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Mode</span>
              <Badge variant={session.mode === "demo" ? "secondary" : "outline"}>
                {session.mode === "demo" ? "demo gateway (built-in simulation)" : "live gateway"}
              </Badge>
            </div>
            <div className="flex items-center justify-between gap-2">
              <span className="shrink-0 text-muted-foreground">Gateway URL</span>
              <span className="min-w-0 font-mono text-xs break-all">{session.base ?? "internal"}</span>
            </div>
            {session.connectedAt ? (
              <div className="flex items-center justify-between">
                <span className="text-muted-foreground">Connected</span>
                <span className="font-mono text-xs">{new Date(session.connectedAt).toLocaleTimeString("en-US", { hour12: false })}</span>
              </div>
            ) : null}
            <Separator />
            <p className="flex items-start gap-2 text-xs text-muted-foreground">
              <Info className="mt-0.5 h-3 w-3 shrink-0" />
              <span>
                In live mode the master key lives in an httpOnly cookie used only by the server-side proxy; the UI never
                sees it. Management endpoints (models, keys, routing) are demo-mode capabilities — the gateway v1.0.0
                management plane is its YAML file plus <span className="font-mono">POST /config/reload</span>, which the
                console proxies in live mode.
              </span>
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="flex items-center gap-2 text-sm">
              <Wifi className="h-4 w-4" /> Connection
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Button
                variant={session.mode === "demo" ? "default" : "outline"}
                onClick={() => switchMut.mutate({ mode: "demo" })}
                disabled={switchMut.isPending}
                className="h-auto justify-start py-3"
              >
                <div className="text-left">
                  <span className="flex items-center gap-1.5"><FlaskConical className="h-4 w-4" /> Demo gateway</span>
                  <span className="mt-0.5 block text-xs opacity-70">Built-in simulation, full management</span>
                </div>
              </Button>
              <Button
                variant={session.mode === "live" ? "default" : "outline"}
                onClick={() => setLiveOpen(true)}
                disabled={switchMut.isPending}
                className="h-auto justify-start py-3"
              >
                <div className="text-left">
                  <span className="flex items-center gap-1.5"><Wifi className="h-4 w-4" /> Live gateway</span>
                  <span className="mt-0.5 block text-xs opacity-70">Real gateway operational API</span>
                </div>
              </Button>
            </div>
            {session.mode === "demo" ? (
              <Button variant="outline" className="w-full" onClick={() => resetMut.mutate()} disabled={resetMut.isPending}>
                <RefreshCw className="mr-2 h-4 w-4" /> Reseed demo data
              </Button>
            ) : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-sm">Appearance</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="grid grid-cols-3 gap-3">
              {[
                { id: "light", label: "Light", icon: Sun },
                { id: "dark", label: "Dark", icon: Moon },
                { id: "system", label: "System", icon: MonitorSmartphone },
              ].map((opt) => (
                <Button
                  key={opt.id}
                  variant={theme === opt.id ? "default" : "outline"}
                  onClick={() => setTheme(opt.id)}
                  className="h-auto flex-col gap-1 py-3"
                >
                  <opt.icon className="h-4 w-4" />
                  {opt.label}
                </Button>
              ))}
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="flex items-center gap-2 text-sm">
              <Laptop className="h-4 w-4" /> About
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-2 text-sm text-muted-foreground">
            <p className="flex justify-between"><span>Console</span><span className="font-mono text-foreground">v1.1.0</span></p>
            <p className="flex justify-between"><span>Target gateway</span><span className="font-mono text-foreground">llm-gateway v1.0.0 (Lauren)</span></p>
            <p className="flex justify-between"><span>Stack</span><span className="font-mono text-foreground">Next.js 16 · TypeScript · Tailwind 4</span></p>
            <Separator className="my-2" />
            <Button
              variant="outline"
              className="w-full text-red-600 hover:text-red-700"
              onClick={async () => {
                await api.disconnect();
                toast.success("Disconnected");
                router.refresh();
              }}
            >
              <LogOut className="mr-2 h-4 w-4" /> Disconnect and lock console
            </Button>
          </CardContent>
        </Card>
      </div>

      <Dialog open={liveOpen} onOpenChange={setLiveOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Connect to a live gateway</DialogTitle>
            <DialogDescription>
              The console probes <span className="font-mono text-xs">/health</span> with your master key before connecting.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-3 py-1">
            <div className="space-y-1.5">
              <Label htmlFor="live-url">Gateway URL</Label>
              <Input id="live-url" value={gatewayUrl} onChange={(e) => setGatewayUrl(e.target.value)} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="live-key">Master key</Label>
              <Input id="live-key" type="password" value={masterKey} onChange={(e) => setMasterKey(e.target.value)} />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setLiveOpen(false)}>Cancel</Button>
            <Button
              onClick={() => switchMut.mutate({ mode: "live", gatewayUrl, masterKey })}
              disabled={switchMut.isPending || masterKey.length === 0}
            >
              {switchMut.isPending ? "Connecting…" : "Connect"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
