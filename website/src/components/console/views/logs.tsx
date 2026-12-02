"use client";

/** Request logs: filterable operational records with a detail dialog. */

import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Search, ShieldOff, Waves } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { api, formatDateTime, formatMs, formatNumber, formatTime, type RequestRecord } from "@/lib/console-client";
import { HttpBadge, SectionHeader } from "../widgets";

const PAGE_SIZE = 25;

export function LogsView() {
  const [status, setStatus] = useState("all");
  const [model, setModel] = useState("all");
  const [provider, setProvider] = useState("all");
  const [stream, setStream] = useState("all");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(0);
  const [detail, setDetail] = useState<RequestRecord | null>(null);

  const modelsQuery = useQuery({ queryKey: ["models"], queryFn: api.models, refetchInterval: 20000 });
  const aliases = [...new Set((modelsQuery.data?.data ?? []).map((d) => d.alias))];

  const query = useQuery({
    queryKey: ["requests", { status, model, provider, stream, q, page }],
    queryFn: () =>
      api.requests({
        status,
        model,
        provider,
        stream: stream === "all" ? undefined : stream,
        q,
        limit: PAGE_SIZE,
        offset: page * PAGE_SIZE,
      }),
    refetchInterval: 5000,
    placeholderData: (prev) => prev,
  });

  const total = query.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const persistent = query.data?.persistent ?? true;

  const statusOptions = useMemo(
    () => ["all", "200", "400", "401", "403", "404", "429", "500", "503", "529"],
    [],
  );

  function resetPage() {
    setPage(0);
  }

  return (
    <div className="space-y-4">
      <SectionHeader
        title="Request log"
        description={
          persistent
            ? "Operational metadata per request (model, provider, status, latency, tokens). Prompts, completions and credentials are never recorded."
            : "The gateway was started without persistence (database.enabled=false); records shown are process-local."
        }
      />

      {/* Filters */}
      <Card>
        <CardContent className="flex flex-wrap items-center gap-2 px-4 py-3">
          <div className="relative w-full sm:min-w-56 sm:flex-1">
            <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
            <Input
              className="pl-8"
              placeholder="Search request id or deployment…"
              value={q}
              onChange={(e) => {
                setQ(e.target.value);
                resetPage();
              }}
              aria-label="Search requests"
            />
          </div>
          <Select
            value={status}
            onValueChange={(v) => {
              setStatus(v);
              resetPage();
            }}
          >
            <SelectTrigger className="w-28"><SelectValue placeholder="status" /></SelectTrigger>
            <SelectContent>
              {statusOptions.map((s) => (
                <SelectItem key={s} value={s}>{s === "all" ? "all status" : s}</SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select
            value={model}
            onValueChange={(v) => {
              setModel(v);
              resetPage();
            }}
          >
            <SelectTrigger className="w-44"><SelectValue placeholder="model" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">all models</SelectItem>
              {aliases.map((a) => (
                <SelectItem key={a} value={a}>{a}</SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select
            value={provider}
            onValueChange={(v) => {
              setProvider(v);
              resetPage();
            }}
          >
            <SelectTrigger className="w-44"><SelectValue placeholder="provider" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">all providers</SelectItem>
              <SelectItem value="anthropic">anthropic</SelectItem>
              <SelectItem value="openai">openai</SelectItem>
              <SelectItem value="openai_compatible">openai_compatible</SelectItem>
            </SelectContent>
          </Select>
          <Select
            value={stream}
            onValueChange={(v) => {
              setStream(v);
              resetPage();
            }}
          >
            <SelectTrigger className="w-32"><SelectValue placeholder="stream" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">all</SelectItem>
              <SelectItem value="true">streamed</SelectItem>
              <SelectItem value="false">non-stream</SelectItem>
            </SelectContent>
          </Select>
        </CardContent>
      </Card>

      {/* Table */}
      <Card>
        <CardContent className="p-0">
          {query.isLoading ? (
            <Skeleton className="m-4 h-72" />
          ) : (query.data?.data.length ?? 0) === 0 ? (
            <p className="px-4 py-10 text-center text-sm text-muted-foreground">
              No requests match the current filters.
            </p>
          ) : (
            <div className="overflow-x-auto">
              <Table className="min-w-[840px]">
                <TableHeader>
                  <TableRow>
                    <TableHead>Time</TableHead>
                    <TableHead>Request id</TableHead>
                    <TableHead>API</TableHead>
                    <TableHead>Model</TableHead>
                    <TableHead>Deployment</TableHead>
                    <TableHead>Key</TableHead>
                    <TableHead className="text-right">Status</TableHead>
                    <TableHead className="text-right">Latency</TableHead>
                    <TableHead className="text-right">TTFT</TableHead>
                    <TableHead className="text-right">Tokens</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {query.data?.data.map((r) => (
                    <TableRow
                      key={r.requestId}
                      className="cursor-pointer"
                      onClick={() => setDetail(r)}
                    >
                      <TableCell className="whitespace-nowrap font-mono text-xs">{formatTime(r.ts)}</TableCell>
                      <TableCell className="font-mono text-xs">{r.requestId}</TableCell>
                      <TableCell>
                        <Badge variant="secondary" className="font-mono text-[10px]">{r.api}</Badge>
                      </TableCell>
                      <TableCell className="whitespace-nowrap text-sm">
                        {r.model}
                        {r.stream ? <Waves className="ml-1 inline h-3 w-3 text-muted-foreground" /> : null}
                      </TableCell>
                      <TableCell className="max-w-40 truncate font-mono text-xs" title={r.deployment}>
                        {r.deployment}
                      </TableCell>
                      <TableCell className="text-xs text-muted-foreground">{r.keyName}</TableCell>
                      <TableCell className="text-right"><HttpBadge status={r.status} /></TableCell>
                      <TableCell className="whitespace-nowrap text-right font-mono text-xs">{formatMs(r.latencyMs)}</TableCell>
                      <TableCell className="whitespace-nowrap text-right font-mono text-xs">{formatMs(r.ttftMs)}</TableCell>
                      <TableCell className="whitespace-nowrap text-right font-mono text-xs">
                        {formatNumber(r.inputTokens)}/{formatNumber(r.outputTokens)}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}

          {/* Pagination */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-t px-3 py-2.5 text-xs text-muted-foreground sm:px-4">
            <span>
              {total === 0 ? "0 records" : `Showing ${page * PAGE_SIZE + 1}–${Math.min((page + 1) * PAGE_SIZE, total)} of ${formatNumber(total)}`}
            </span>
            <div className="flex items-center gap-1.5">
              <Button variant="outline" size="sm" className="h-9 sm:h-8" disabled={page === 0} onClick={() => setPage(page - 1)}>
                <ChevronLeft className="h-3.5 w-3.5" /> Prev
              </Button>
              <span className="px-1.5 tabular-nums">Page {page + 1} / {pages}</span>
              <Button variant="outline" size="sm" className="h-9 sm:h-8" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>
                Next <ChevronRight className="ml-1 h-3.5 w-3.5" />
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

      <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <ShieldOff className="h-3.5 w-3.5" />
        The gateway records no prompt or completion content and no credentials — request ids are correlation handles only.
      </p>

      {/* Detail dialog */}
      <Dialog open={detail !== null} onOpenChange={(open) => !open && setDetail(null)}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle className="font-mono text-sm">{detail?.requestId}</DialogTitle>
            <DialogDescription>Operational metadata of this request</DialogDescription>
          </DialogHeader>
          {detail ? (
            <dl className="grid grid-cols-[120px_1fr] gap-x-4 gap-y-2 text-sm">
              <dt className="text-muted-foreground">Timestamp</dt>
              <dd className="font-mono text-xs">{formatDateTime(detail.ts)}</dd>
              <dt className="text-muted-foreground">API surface</dt>
              <dd>{detail.api === "anthropic" ? "POST /v1/messages" : "POST /v1/chat/completions"}</dd>
              <dt className="text-muted-foreground">Model alias</dt>
              <dd className="font-mono text-xs">{detail.model}</dd>
              <dt className="text-muted-foreground">Deployment</dt>
              <dd className="font-mono text-xs">{detail.deployment}</dd>
              <dt className="text-muted-foreground">Provider</dt>
              <dd className="font-mono text-xs">{detail.provider}</dd>
              <dt className="text-muted-foreground">Status</dt>
              <dd><HttpBadge status={detail.status} /></dd>
              {detail.errorCode ? (
                <>
                  <dt className="text-muted-foreground">Error code</dt>
                  <dd className="font-mono text-xs text-red-600 dark:text-red-400">{detail.errorCode}</dd>
                </>
              ) : null}
              <dt className="text-muted-foreground">Latency</dt>
              <dd className="font-mono text-xs">{formatMs(detail.latencyMs)}</dd>
              <dt className="text-muted-foreground">TTFT</dt>
              <dd className="font-mono text-xs">{detail.stream ? formatMs(detail.ttftMs) : "n/a (non-stream)"}</dd>
              <dt className="text-muted-foreground">Tokens</dt>
              <dd className="font-mono text-xs">{detail.inputTokens} in / {detail.outputTokens} out</dd>
              <dt className="text-muted-foreground">Streaming</dt>
              <dd>{detail.stream ? "yes (SSE)" : "no"}</dd>
              <dt className="text-muted-foreground">Virtual key</dt>
              <dd className="font-mono text-xs">{detail.keyName}</dd>
              <dt className="text-muted-foreground">Failovers</dt>
              <dd className="font-mono text-xs">{detail.failovers}</dd>
            </dl>
          ) : null}
        </DialogContent>
      </Dialog>
    </div>
  );
}
