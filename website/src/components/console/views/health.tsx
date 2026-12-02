"use client";

/** Health: probes, per-deployment breaker detail, failure drills. */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Activity, CircleCheck, HeartPulse, RefreshCw, ShieldAlert, Zap } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { Separator } from "@/components/ui/separator";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { api, formatUptime } from "@/lib/console-client";
import { EmptyState, KpiCard, SectionHeader, StatusBadge } from "../widgets";

export function HealthView() {
  const qc = useQueryClient();
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ["health"],
    queryFn: api.health,
    refetchInterval: 4000,
  });

  const actionMut = useMutation({
    mutationFn: (vars: { action: string; deployment?: string; count?: number }) => api.healthAction(vars),
    onSuccess: (_r, vars) => {
      if (vars.action === "burst") toast.success(`Injected ${vars.count ?? 60} requests`);
      else toast.success("Probe executed");
      qc.invalidateQueries({ queryKey: ["health"] });
      qc.invalidateQueries({ queryKey: ["overview"] });
      qc.invalidateQueries({ queryKey: ["requests"] });
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Action failed"),
  });

  if (isError) {
    return (
      <EmptyState
        icon={<ShieldAlert className="h-6 w-6" />}
        title="Health report unavailable"
        description={error instanceof Error ? error.message : "The gateway did not respond"}
      />
    );
  }

  const deployments = Object.entries(data?.deployments ?? {});
  const healthy = deployments.filter(([, v]) => v.state === "closed").length;
  const openBreakers = deployments.filter(([, v]) => v.state === "open").length;
  const halfOpen = deployments.filter(([, v]) => v.state === "half_open").length;
  const readonly = data?.readonly ?? true;
  const isDemo = data?.mode === "demo";

  return (
    <div className="space-y-5">
      <SectionHeader
        title="Gateway health"
        description={
          readonly && !isDemo
            ? "Live report from GET /health on the gateway."
            : "The report mirrors the gateway's GET /health: aggregate status plus per-deployment breaker state."
        }
        actions={
          isDemo ? (
            <>
              <Button
                variant="outline"
                onClick={() => actionMut.mutate({ action: "burst", count: 80 })}
                disabled={actionMut.isPending}
              >
                <Zap className="mr-2 h-4 w-4" /> Inject load burst
              </Button>
              <Button variant="outline" onClick={() => qc.invalidateQueries({ queryKey: ["health"] })}>
                <RefreshCw className="mr-2 h-4 w-4" /> Refresh
              </Button>
            </>
          ) : null
        }
      />

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <KpiCard
          loading={isLoading}
          label="Overall status"
          value={data?.status ?? "—"}
          tone={data?.status === "healthy" ? "good" : data?.status === "degraded" ? "warn" : "bad"}
          icon={<HeartPulse className="h-4 w-4" />}
        />
        <KpiCard loading={isLoading} label="Models registered" value={String(data?.models ?? "—")} />
        <KpiCard
          loading={isLoading}
          label="Uptime"
          value={formatUptime(data?.uptime_seconds)}
          icon={<Activity className="h-4 w-4" />}
        />
        <KpiCard
          loading={isLoading}
          label="Config snapshot"
          value={data?.config_version ?? "—"}
          icon={<CircleCheck className="h-4 w-4" />}
        />
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">GET /health/liveliness</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3 text-sm sm:flex-row sm:items-center">
            <Badge variant="outline" className="w-fit gap-1 border-emerald-500/40 text-emerald-700 dark:text-emerald-400">
              <CircleCheck className="h-3 w-3" /> 200 OK
            </Badge>
            <span className="text-muted-foreground">
              {`{ "status": "alive" }`} — the process is up and accepting connections.
            </span>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">GET /health/readiness</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3 text-sm sm:flex-row sm:items-center">
            <Badge
              variant="outline"
              className={
                data && data.models != null && data.models > 0 && data.status !== "unhealthy"
                  ? "w-fit gap-1 border-emerald-500/40 text-emerald-700 dark:text-emerald-400"
                  : "w-fit gap-1 border-red-500/40 text-red-700 dark:text-red-400"
              }
            >
              <CircleCheck className="h-3 w-3" /> {data?.models != null && data.models > 0 ? "200 ready" : "503 not_ready"}
            </Badge>
            <span className="text-muted-foreground">
              Readiness fails with no models configured or when every breaker is open.
            </span>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm">Deployment state</CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          {isLoading ? (
            <Skeleton className="m-4 h-40" />
          ) : deployments.length === 0 ? (
            <p className="px-4 py-8 text-center text-sm text-muted-foreground">
              {data?.error ? data.error : "No deployment state reported."}
            </p>
          ) : (
            <div className="overflow-x-auto">
              <Table className="min-w-[560px]">
                <TableHeader>
                  <TableRow>
                    <TableHead>Deployment</TableHead>
                    <TableHead>Breaker</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Last error</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {deployments.map(([id, entry]) => (
                    <TableRow key={id}>
                      <TableCell className="font-mono text-xs">{id}</TableCell>
                      <TableCell><StatusBadge state={entry.state} /></TableCell>
                      <TableCell className="text-sm">{entry.status}</TableCell>
                      <TableCell className="max-w-72 truncate font-mono text-xs text-red-600 dark:text-red-400">
                        {entry.last_error ?? "—"}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </CardContent>
      </Card>

      {isDemo ? (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Failure drills (demo)</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <p className="text-xs text-muted-foreground">
              Simulate upstream outages to watch the router fail over and the breakers trip. Open breakers recover
              automatically: after <span className="font-mono">cooldown_time</span> the breaker half-opens and a
              successful probe closes it.
            </p>
            <Separator />
            <div className="flex flex-wrap gap-2">
              {deployments.map(([id, entry]) =>
                entry.state === "closed" ? (
                  <Button
                    key={id}
                    variant="outline"
                    size="sm"
                    className="text-amber-700 dark:text-amber-400"
                    onClick={() => actionMut.mutate({ action: "trip", deployment: id })}
                    disabled={actionMut.isPending}
                  >
                    <Zap className="mr-1.5 h-3.5 w-3.5" /> Trip {id}
                  </Button>
                ) : (
                  <Button
                    key={id}
                    variant="outline"
                    size="sm"
                    onClick={() => actionMut.mutate({ action: "recover", deployment: id })}
                    disabled={actionMut.isPending}
                  >
                    <RefreshCw className="mr-1.5 h-3.5 w-3.5" /> Recover {id}
                  </Button>
                ),
              )}
            </div>
            <p className="text-xs text-muted-foreground">
              Current drill state: {healthy} closed · {halfOpen} half-open · {openBreakers} open
            </p>
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
