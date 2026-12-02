"use client";

/** Connection screen: enter the console via the built-in demo gateway or a live one. */

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { zodResolver } from "@hookform/resolvers/zod";
import { toast } from "sonner";
import {
  Activity,
  ArrowRight,
  FlaskConical,
  KeyRound,
  Loader2,
  Server,
  ShieldCheck,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";
import { api, ApiError } from "@/lib/console-client";

const liveSchema = z.object({
  gatewayUrl: z.string().url("Enter a valid http(s) URL"),
  masterKey: z.string().min(1, "Master key is required"),
});
type LiveForm = z.infer<typeof liveSchema>;

export function LoginScreen() {
  const router = useRouter();
  const qc = useQueryClient();
  const [mode, setMode] = useState<"demo" | "live">("demo");
  const [busy, setBusy] = useState(false);

  const liveForm = useForm<LiveForm>({
    resolver: zodResolver(liveSchema),
    defaultValues: { gatewayUrl: "http://127.0.0.1:4000", masterKey: "" },
  });

  async function connectDemo() {
    setBusy(true);
    try {
      await api.connect({ mode: "demo" });
      toast.success("Connected to the built-in demo gateway");
      await qc.invalidateQueries({ queryKey: ["session"] });
      router.refresh();
    } catch (error) {
      toast.error(error instanceof ApiError ? error.message : "Failed to connect");
    } finally {
      setBusy(false);
    }
  }

  async function connectLive(values: LiveForm) {
    setBusy(true);
    try {
      await api.connect({ mode: "live", gatewayUrl: values.gatewayUrl, masterKey: values.masterKey });
      toast.success("Connected to the live gateway");
      await qc.invalidateQueries({ queryKey: ["session"] });
      router.refresh();
    } catch (error) {
      toast.error(error instanceof ApiError ? error.message : "Failed to connect");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="min-h-screen bg-muted/40">
      <div className="mx-auto flex min-h-screen w-full max-w-5xl flex-col justify-center px-4 py-10">
        <div className="mb-8 flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-primary text-primary-foreground">
            <Activity className="h-6 w-6" />
          </div>
          <div>
            <h1 className="text-2xl font-bold tracking-tight">LLM Gateway Console</h1>
            <p className="text-sm text-muted-foreground">
              Administrative console for the Lauren LLM Gateway — models, routing, keys, metrics and health
            </p>
          </div>
          <Badge variant="outline" className="ml-auto font-mono">v1.1.0</Badge>
        </div>

        <div className="grid gap-4 md:grid-cols-2">
          <Card className={mode === "demo" ? "ring-2 ring-primary" : undefined} onClick={() => setMode("demo")}>
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <FlaskConical className="h-4 w-4" /> Demo gateway
                <Badge variant="secondary" className="ml-auto">Built-in</Badge>
              </CardTitle>
              <CardDescription>
                A simulated gateway seeded from the example <span className="font-mono text-xs">litellm.yaml</span>.
                Live traffic, failovers and circuit breakers run inside this page — ideal for exploring the console.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <Button className="w-full" onClick={connectDemo} disabled={busy || mode === "demo" && busy}>
                {busy && mode === "demo" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                Enter demo console <ArrowRight className="ml-2 h-4 w-4" />
              </Button>
            </CardContent>
          </Card>

          <Card
            className={mode === "live" ? "ring-2 ring-primary" : undefined}
            onClick={() => setMode("live")}
          >
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <Server className="h-4 w-4" /> Live gateway
                <Badge variant="outline" className="ml-auto">Master key</Badge>
              </CardTitle>
              <CardDescription>
                Connect to a running gateway instance. The console reads its
                real <span className="font-mono text-xs">/config</span>, <span className="font-mono text-xs">/metrics</span>,{" "}
                <span className="font-mono text-xs">/health</span> and <span className="font-mono text-xs">/requests</span> endpoints.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <form
                onSubmit={liveForm.handleSubmit(connectLive)}
                className="space-y-3"
                onClick={(e) => e.stopPropagation()}
                onFocus={() => setMode("live")}
              >
                <div className="space-y-1.5">
                  <Label htmlFor="gatewayUrl">Gateway URL</Label>
                  <Input id="gatewayUrl" placeholder="http://127.0.0.1:4000" {...liveForm.register("gatewayUrl")} />
                  {liveForm.formState.errors.gatewayUrl ? (
                    <p className="text-xs text-red-600">{liveForm.formState.errors.gatewayUrl.message}</p>
                  ) : null}
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="masterKey" className="flex items-center gap-1">
                    <KeyRound className="h-3 w-3" /> Master key
                  </Label>
                  <Input
                    id="masterKey"
                    type="password"
                    placeholder="GATEWAY_MASTER_KEY value"
                    autoComplete="current-password"
                    {...liveForm.register("masterKey")}
                  />
                  {liveForm.formState.errors.masterKey ? (
                    <p className="text-xs text-red-600">{liveForm.formState.errors.masterKey.message}</p>
                  ) : null}
                </div>
                <Button type="submit" className="w-full" disabled={busy}>
                  {busy && mode === "live" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                  Connect <ArrowRight className="ml-2 h-4 w-4" />
                </Button>
              </form>
            </CardContent>
          </Card>
        </div>

        <Separator className="my-6" />
        <div className="flex flex-wrap items-center justify-center gap-x-6 gap-y-2 text-xs text-muted-foreground">
          <span className="flex items-center gap-1.5">
            <ShieldCheck className="h-3.5 w-3.5" /> Master key is kept in an httpOnly cookie and never exposed to the UI
          </span>
          <span>Management actions are available in demo mode; live mode is read-only over gateway v1.0.0</span>
        </div>
      </div>
    </div>
  );
}
