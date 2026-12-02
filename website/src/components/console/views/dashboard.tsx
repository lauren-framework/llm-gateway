"use client";

/** Dashboard: KPIs, traffic/latency/token charts, deployment strip, recent requests, events. */

import { useQuery } from "@tanstack/react-query";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip as RTooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  Coins,
  Gauge,
  Radio,
  Timer,
  Waves,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ScrollArea } from "@/components/ui/scroll-area";
import { api, formatMs, formatNumber, formatTime, formatUptime } from "@/lib/console-client";
import type { Overview } from "@/lib/console-client";
import { HttpBadge, KpiCard, LiveDot, SectionHeader, StatusBadge, EmptyState } from "../widgets";

const COLORS = ["#10b981", "#f59e0b", "#ef4444", "#14b8a6", "#a855f7", "#f97316"];
const STATUS_COLORS: Record<string, string> = {
  "200": "#10b981",
  "429": "#f59e0b",
  "500": "#ef4444",
  "503": "#f97316",
  "529": "#a855f7",
};

export function DashboardView() {
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ["overview"],
    queryFn: api.overview,
    refetchInterval: 4000,
  });

  if (isError) {
    return (
      <EmptyState
        icon={<AlertTriangle className="h-6 w-6" />}
        title="Gateway data unavailable"
        description={error instanceof Error ? error.message : "The gateway did not respond"}
      />
    );
  }

  return (
    <div className="space-y-5">
      {/* KPI row */}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <KpiCard
          loading={isLoading}
          label="Requests (1h)"
          value={formatNumber(data?.kpis.total ?? 0)}
          hint={`${formatNumber(data?.kpis.err ?? 0)} failed`}
          icon={<Activity className="h-4 w-4" />}
        />
        <KpiCard
          loading={isLoading}
          label="Success rate"
          value={data ? `${(data.kpis.successRate * 100).toFixed(1)}%` : "—"}
          tone={data && data.kpis.successRate >= 0.95 ? "good" : data && data.kpis.successRate >= 0.9 ? "warn" : "bad"}
          icon={<Gauge className="h-4 w-4" />}
        />
        <KpiCard
          loading={isLoading}
          label="Latency p95"
          value={formatMs(data?.kpis.p95 ?? null)}
          hint={data?.kpis.p50 != null ? `p50 ${formatMs(data.kpis.p50)}` : undefined}
          icon={<Timer className="h-4 w-4" />}
        />
        <KpiCard
          loading={isLoading}
          label="TTFT p95"
          value={formatMs(data?.kpis.ttftP95 ?? null)}
          hint={data?.kpis.ttftP50 != null ? `p50 ${formatMs(data.kpis.ttftP50)}` : undefined}
          icon={<ArrowUpRight className="h-4 w-4" />}
        />
        <KpiCard
          loading={isLoading}
          label="Tokens in"
          value={formatNumber(data?.kpis.tokensIn ?? 0)}
          icon={<Coins className="h-4 w-4" />}
        />
        <KpiCard
          loading={isLoading}
          label="Tokens out"
          value={formatNumber(data?.kpis.tokensOut ?? 0)}
          icon={<Coins className="h-4 w-4" />}
        />
      </div>

      {/* Gauges strip */}
      <Card>
        <CardContent className="flex flex-wrap items-center gap-x-4 gap-y-2 px-3 py-3 text-sm sm:px-4 sm:gap-x-8">
          <span className="flex items-center gap-2">
            <LiveDot />
            <span className="text-muted-foreground">Gateway</span>
            {data ? <StatusBadge state={data.overallHealth} /> : <Skeleton className="h-5 w-16" />}
          </span>
          <span className="text-muted-foreground">
            Active streams <strong className="ml-1 tabular-nums text-foreground">{data?.kpis.activeStreams ?? "—"}</strong>
          </span>
          <span className="text-muted-foreground">
            Concurrent requests <strong className="ml-1 tabular-nums text-foreground">{data?.kpis.concurrent ?? "—"}</strong>
          </span>
          {data?.kpis.streamRequests != null ? (
            <span className="text-muted-foreground">
              Streamed (1h) <strong className="ml-1 tabular-nums text-foreground">{formatNumber(data.kpis.streamRequests)}</strong>
            </span>
          ) : null}
          <span className="text-muted-foreground">
            Snapshot <strong className="ml-1 font-mono text-foreground">{data?.configVersion ?? "—"}</strong>
          </span>
          <span className="text-muted-foreground">
            Uptime <strong className="ml-1 tabular-nums text-foreground">{formatUptime(data?.uptimeSeconds)}</strong>
          </span>
        </CardContent>
      </Card>

      {/* Traffic + latency charts */}
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Requests per minute</CardTitle>
          </CardHeader>
          <CardContent className="h-52 sm:h-64">
            {data && data.series.length > 0 ? (
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={data.series} margin={{ top: 4, right: 8, bottom: 0, left: -18 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="currentColor" opacity={0.12} />
                  <XAxis
                    dataKey="ts"
                    tickFormatter={(t) => formatTime(Number(t)).slice(0, 5)}
                    fontSize={10}
                    stroke="currentColor"
                    opacity={0.5}
                    minTickGap={40}
                  />
                  <YAxis fontSize={10} stroke="currentColor" opacity={0.5} allowDecimals={false} />
                  <RTooltip
                    labelFormatter={(t) => formatTime(Number(t))}
                    formatter={(value, name) => [String(value), String(name)]}
                    contentStyle={{ fontSize: 12 }}
                  />
                  <Area dataKey="ok" stackId="1" stroke="#10b981" fill="#10b981" fillOpacity={0.25} name="ok" />
                  <Area dataKey="err" stackId="1" stroke="#ef4444" fill="#ef4444" fillOpacity={0.4} name="errors" />
                </AreaChart>
              </ResponsiveContainer>
            ) : (
              <ChartSkeleton />
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Latency percentiles (ms)</CardTitle>
          </CardHeader>
          <CardContent className="h-52 sm:h-64">
            {data && data.series.length > 0 && data.kpis.p50 != null ? (
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={data.series} margin={{ top: 4, right: 8, bottom: 0, left: -18 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="currentColor" opacity={0.12} />
                  <XAxis
                    dataKey="ts"
                    tickFormatter={(t) => formatTime(Number(t)).slice(0, 5)}
                    fontSize={10}
                    stroke="currentColor"
                    opacity={0.5}
                    minTickGap={40}
                  />
                  <YAxis fontSize={10} stroke="currentColor" opacity={0.5} />
                  <RTooltip labelFormatter={(t) => formatTime(Number(t))} contentStyle={{ fontSize: 12 }} />
                  <Line dataKey="p50" stroke="#10b981" dot={false} strokeWidth={2} name="p50" />
                  <Line dataKey="p95" stroke="#f59e0b" dot={false} strokeWidth={2} name="p95" />
                  <Line dataKey="p99" stroke="#ef4444" dot={false} strokeWidth={2} name="p99" />
                </LineChart>
              </ResponsiveContainer>
            ) : (
              <ChartSkeleton />
            )}
          </CardContent>
        </Card>
      </div>

      {/* Tokens + status + providers */}
      <div className="grid gap-4 lg:grid-cols-3">
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Token usage per minute</CardTitle>
          </CardHeader>
          <CardContent className="h-48 sm:h-56">
            {data && data.series.length > 0 ? (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={data.series.slice(-30)} margin={{ top: 4, right: 8, bottom: 0, left: -18 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="currentColor" opacity={0.12} />
                  <XAxis
                    dataKey="ts"
                    tickFormatter={(t) => formatTime(Number(t)).slice(0, 5)}
                    fontSize={10}
                    stroke="currentColor"
                    opacity={0.5}
                    minTickGap={30}
                  />
                  <YAxis fontSize={10} stroke="currentColor" opacity={0.5} tickFormatter={(v) => formatNumber(Number(v))} />
                  <RTooltip labelFormatter={(t) => formatTime(Number(t))} contentStyle={{ fontSize: 12 }} />
                  <Bar dataKey="tokensIn" fill="#14b8a6" name="input" radius={[3, 3, 0, 0]} />
                  <Bar dataKey="tokensOut" fill="#10b981" name="output" radius={[3, 3, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            ) : (
              <ChartSkeleton />
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Status distribution (1h)</CardTitle>
          </CardHeader>
          <CardContent className="h-48 sm:h-56">
            {data && Object.keys(data.byStatus).length > 0 ? (
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie
                    data={Object.entries(data.byStatus).map(([code, count]) => ({ code, count }))}
                    dataKey="count"
                    nameKey="code"
                    innerRadius={45}
                    outerRadius={70}
                    paddingAngle={2}
                  >
                    {Object.entries(data.byStatus).map(([code]) => (
                      <Cell key={code} fill={STATUS_COLORS[code] ?? "#a855f7"} />
                    ))}
                  </Pie>
                  <RTooltip contentStyle={{ fontSize: 12 }} />
                </PieChart>
              </ResponsiveContainer>
            ) : (
              <ChartSkeleton />
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Traffic by provider (1h)</CardTitle>
          </CardHeader>
          <CardContent className="h-48 sm:h-56">
            {data && Object.keys(data.byProvider).length > 0 ? (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={Object.entries(data.byProvider).map(([provider, v]) => ({ provider, ...v }))}
                  layout="vertical"
                  margin={{ top: 4, right: 8, bottom: 0, left: 10 }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="currentColor" opacity={0.12} />
                  <XAxis type="number" fontSize={10} stroke="currentColor" opacity={0.5} allowDecimals={false} />
                  <YAxis dataKey="provider" type="category" fontSize={10} width={92} stroke="currentColor" opacity={0.7} />
                  <RTooltip contentStyle={{ fontSize: 12 }} />
                  <Bar dataKey="total" fill="#14b8a6" name="total" radius={[0, 3, 3, 0]} />
                  <Bar dataKey="err" fill="#ef4444" name="errors" radius={[0, 3, 3, 0]} />
                </BarChart>
              </ResponsiveContainer>
            ) : (
              <ChartSkeleton />
            )}
          </CardContent>
        </Card>
      </div>

      {/* Deployment strip */}
      <div>
        <SectionHeader
          title="Deployment health"
          description="Circuit breaker state per upstream deployment"
        />
        <div className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {data?.deployments.map((d) => (
            <Card key={d.id}>
              <CardContent className="p-4">
                <div className="flex items-center justify-between gap-2">
                  <p className="truncate font-mono text-xs font-medium" title={d.id}>{d.id}</p>
                  <StatusBadge state={d.state} />
                </div>
                <p className="mt-1 truncate text-xs text-muted-foreground" title={d.apiBase}>{d.apiBase}</p>
                {d.lastError ? (
                  <p className="mt-1.5 truncate text-xs text-red-600 dark:text-red-400" title={d.lastError}>
                    {d.lastError}
                  </p>
                ) : null}
              </CardContent>
            </Card>
          ))}
        </div>
      </div>

      {/* Recent + events */}
      <div className="grid gap-4 xl:grid-cols-3">
        <Card className="xl:col-span-2">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Recent requests</CardTitle>
          </CardHeader>
          <CardContent>
            {data && data.recent.length > 0 ? (
              <div className="max-h-72 overflow-y-auto rounded-md border">
                <Table className="min-w-[560px]">
                  <TableHeader>
                    <TableRow>
                      <TableHead>Time</TableHead>
                      <TableHead>Request</TableHead>
                      <TableHead>Model</TableHead>
                      <TableHead>Deployment</TableHead>
                      <TableHead className="text-right">Status</TableHead>
                      <TableHead className="text-right">Latency</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {data.recent.map((r) => (
                      <TableRow key={r.requestId}>
                        <TableCell className="whitespace-nowrap font-mono text-xs">{formatTime(r.ts)}</TableCell>
                        <TableCell className="font-mono text-xs">{r.requestId}</TableCell>
                        <TableCell className="text-xs">
                          {r.model}
                          {r.stream ? <Waves className="ml-1 inline h-3 w-3 text-muted-foreground" /> : null}
                        </TableCell>
                        <TableCell className="max-w-40 truncate font-mono text-xs" title={r.deployment}>{r.deployment}</TableCell>
                        <TableCell className="text-right"><HttpBadge status={r.status} /></TableCell>
                        <TableCell className="whitespace-nowrap text-right font-mono text-xs">{formatMs(r.latencyMs)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
              ) : (
                <Skeleton className="h-40 w-full" />
              )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="flex items-center gap-2 text-sm">
              <Radio className="h-4 w-4" /> Operational events
            </CardTitle>
          </CardHeader>
          <CardContent>
            <ScrollArea className="max-h-72">
              {data && data.events.length > 0 ? (
                <ul className="space-y-2.5">
                  {data.events.map((e) => (
                    <li key={e.id} className="flex gap-2.5 text-xs">
                      <span
                        className={
                          e.severity === "error"
                            ? "mt-1 h-1.5 w-1.5 shrink-0 rounded-full bg-red-500"
                            : e.severity === "warning"
                              ? "mt-1 h-1.5 w-1.5 shrink-0 rounded-full bg-amber-500"
                              : "mt-1 h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-500"
                        }
                        aria-hidden
                      />
                      <div className="min-w-0">
                        <p className="leading-snug">{e.message}</p>
                        <p className="mt-0.5 font-mono text-[10px] text-muted-foreground">
                          {formatTime(e.ts)} · {e.kind}
                        </p>
                      </div>
                    </li>
                  ))}
                </ul>
              ) : (
                <Skeleton className="h-40 w-full" />
              )}
            </ScrollArea>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

function ChartSkeleton() {
  return (
    <div className="flex h-full items-center justify-center">
      <Skeleton className="h-40 w-full" />
    </div>
  );
}
