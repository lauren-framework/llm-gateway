"use client";

/** Metrics: parsed Prometheus families plus the raw exposition text. */

import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Copy, FileClock, Waves } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { api, formatNumber } from "@/lib/console-client";
import { EmptyState, KpiCard, SectionHeader } from "../widgets";

export function MetricsView() {
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ["metrics"],
    queryFn: api.metrics,
    refetchInterval: 4000,
  });

  if (isError) {
    return (
      <EmptyState
        icon={<AlertTriangle className="h-6 w-6" />}
        title="Metrics unavailable"
        description={error instanceof Error ? error.message : "The gateway did not respond"}
      />
    );
  }

  const parsed = data?.parsed;
  const totalRequests = parsed?.requests.reduce((a, r) => a + r.count, 0) ?? 0;
  const totalTokensIn = parsed?.tokens.filter((t) => t.kind === "input").reduce((a, t) => a + t.count, 0) ?? 0;
  const totalTokensOut = parsed?.tokens.filter((t) => t.kind === "output").reduce((a, t) => a + t.count, 0) ?? 0;
  const totalErrors = parsed?.providerErrors.reduce((a, e) => a + e.count, 0) ?? 0;

  return (
    <div className="space-y-5">
      <SectionHeader
        title="Prometheus metrics"
        description={
          data?.mode === "demo"
            ? "Rendered by the simulated gateway in the exact exposition format of /metrics."
            : "Fetched live from the gateway's /metrics endpoint."
        }
        actions={
          <Button
            variant="outline"
            onClick={() => {
              if (data?.text) {
                void navigator.clipboard.writeText(data.text);
                toast.success("Prometheus text copied");
              }
            }}
          >
            <Copy className="mr-2 h-4 w-4" /> Copy exposition text
          </Button>
        }
      />

      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <KpiCard loading={isLoading} label="Requests total" value={formatNumber(totalRequests)} />
        <KpiCard loading={isLoading} label="Tokens in" value={formatNumber(totalTokensIn)} />
        <KpiCard loading={isLoading} label="Tokens out" value={formatNumber(totalTokensOut)} />
        <KpiCard loading={isLoading} label="Provider errors" value={formatNumber(totalErrors)} tone={totalErrors > 0 ? "warn" : "default"} />
        <KpiCard loading={isLoading} label="Active streams" value={String(parsed?.gauges.activeStreams ?? "—")} />
        <KpiCard loading={isLoading} label="Concurrent reqs" value={String(parsed?.gauges.concurrent ?? "—")} />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">llm_gateway_request_duration_seconds</CardTitle>
          </CardHeader>
          <CardContent>
            {isLoading ? (
              <Skeleton className="h-44 w-full" />
            ) : parsed && parsed.latency.length > 0 ? (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Model</TableHead>
                    <TableHead className="text-right">Count</TableHead>
                    <TableHead className="text-right">Mean</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {parsed.latency.map((l) => (
                    <TableRow key={l.model}>
                      <TableCell className="font-mono text-xs">{l.model}</TableCell>
                      <TableCell className="text-right tabular-nums">{formatNumber(l.count)}</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {l.avgMs >= 1000 ? `${(l.avgMs / 1000).toFixed(2)}s` : `${l.avgMs}ms`}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ) : (
              <p className="px-2 py-6 text-center text-xs text-muted-foreground">No observations yet</p>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">llm_gateway_time_to_first_token_seconds</CardTitle>
          </CardHeader>
          <CardContent>
            {isLoading ? (
              <Skeleton className="h-44 w-full" />
            ) : parsed && parsed.ttft.length > 0 ? (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>
                      <span className="inline-flex items-center gap-1"><Waves className="h-3 w-3" /> Provider</span>
                    </TableHead>
                    <TableHead className="text-right">Count</TableHead>
                    <TableHead className="text-right">Mean</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {parsed.ttft.map((t) => (
                    <TableRow key={t.provider}>
                      <TableCell className="font-mono text-xs">{t.provider}</TableCell>
                      <TableCell className="text-right tabular-nums">{formatNumber(t.count)}</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {t.avgMs >= 1000 ? `${(t.avgMs / 1000).toFixed(2)}s` : `${t.avgMs}ms`}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ) : (
              <p className="px-2 py-6 text-center text-xs text-muted-foreground">No observations yet</p>
            )}
          </CardContent>
        </Card>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">llm_gateway_provider_errors_total</CardTitle>
          </CardHeader>
          <CardContent>
            {isLoading ? (
              <Skeleton className="h-44 w-full" />
            ) : parsed && parsed.providerErrors.length > 0 ? (
              <div className="max-h-44 overflow-y-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Provider</TableHead>
                      <TableHead>Code</TableHead>
                      <TableHead className="text-right">Count</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {parsed.providerErrors.map((e) => (
                      <TableRow key={`${e.provider}-${e.code}`}>
                        <TableCell className="font-mono text-xs">{e.provider}</TableCell>
                        <TableCell className="font-mono text-xs">{e.code}</TableCell>
                        <TableCell className="text-right tabular-nums">{formatNumber(e.count)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            ) : (
              <p className="px-2 py-6 text-center text-xs text-muted-foreground">No provider errors recorded</p>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Token accounting</CardTitle>
          </CardHeader>
          <CardContent>
            {isLoading ? (
              <Skeleton className="h-44 w-full" />
            ) : parsed && parsed.tokens.length > 0 ? (
              <div className="max-h-44 overflow-y-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Model</TableHead>
                      <TableHead>Kind</TableHead>
                      <TableHead className="text-right">Count</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {parsed.tokens.map((t) => (
                      <TableRow key={`${t.model}-${t.kind}`}>
                        <TableCell className="font-mono text-xs">{t.model}</TableCell>
                        <TableCell>
                          <span className={t.kind === "input" ? "text-teal-600 dark:text-teal-400" : "text-emerald-600 dark:text-emerald-400"}>
                            {t.kind}
                          </span>
                        </TableCell>
                        <TableCell className="text-right tabular-nums">{formatNumber(t.count)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            ) : (
              <p className="px-2 py-6 text-center text-xs text-muted-foreground">No token data yet</p>
            )}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="flex items-center gap-2 text-sm">
            <FileClock className="h-4 w-4" /> Raw exposition text
          </CardTitle>
        </CardHeader>
        <CardContent>
          <pre className="max-h-96 overflow-auto rounded-md bg-muted/60 p-4 font-mono text-[11px] leading-relaxed text-muted-foreground">
            {isLoading ? "Loading…" : data?.text ?? ""}
          </pre>
        </CardContent>
      </Card>
    </div>
  );
}
