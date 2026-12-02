"use client";

/** Routing & reliability: strategy, retries, fallbacks, limits, breaker controls. */

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { CircuitBoard, Info, Plus, RotateCcw, Save, Trash2, Zap } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { Separator } from "@/components/ui/separator";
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
import { api, type DeploymentWithStats, type RoutingSettings } from "@/lib/console-client";
import { EmptyState, SectionHeader, StatusBadge } from "../widgets";

const STRATEGIES = ["simple-shuffle", "priority-based", "round-robin", "weighted"];

interface FormValues {
  strategy: string;
  numRetries: string;
  allowedFails: string;
  cooldown: string;
  fallbacks: { model: string; fallbacks: string[] }[];
  dropParams: boolean;
  requestTimeout: string;
  maxConcurrent: string;
}

export function RoutingView() {
  const { data, isLoading } = useQuery({ queryKey: ["routing"], queryFn: api.routing, refetchInterval: 15000 });
  const modelsQuery = useQuery({ queryKey: ["models"], queryFn: api.models, refetchInterval: 10000 });

  if (isLoading) {
    return <Skeleton className="h-96 w-full" />;
  }
  if (!data?.router) {
    return (
      <EmptyState
        title="Routing settings unavailable"
        description="Live gateways expose router_settings through /config; connect to see them there."
      />
    );
  }

  const models = modelsQuery.data?.data ?? [];
  const aliases = data.aliases ?? [...new Set(models.map((d) => d.alias))];
  // Remount the form when server settings change; edits are preserved otherwise.
  const signature = JSON.stringify([data.router, data.litellm, data.general]);

  return (
    <div className="space-y-5">
      <SectionHeader
        title="Router configuration"
        description={
          data.readonly
            ? "Live mode: settings come from router_settings / litellm_settings in the gateway YAML (read-only here)."
            : "Applied to the live simulation immediately — watch the Dashboard and events feed react."
        }
      />

      <RoutingForm key={signature} settings={data} aliases={aliases} />

      <BreakerPanel
        readonly={data.readonly}
        models={models.map((m) => ({ id: m.id, alias: m.alias, enabled: m.enabled, state: m.state }))}
      />
    </div>
  );
}

function RoutingForm({ settings, aliases }: { settings: RoutingSettings; aliases: string[] }) {
  const readonly = settings.readonly;
  const qc = useQueryClient();

  const [values, setValues] = useState<FormValues>({
    strategy: settings.router?.routing_strategy ?? "simple-shuffle",
    numRetries: String(settings.router?.num_retries ?? 2),
    allowedFails: String(settings.router?.allowed_fails ?? 3),
    cooldown: String(settings.router?.cooldown_time ?? 5),
    fallbacks: settings.router?.fallbacks.map((f) => ({ ...f })) ?? [],
    dropParams: settings.litellm?.drop_params ?? true,
    requestTimeout: String(settings.litellm?.request_timeout ?? 300),
    maxConcurrent: String(settings.general?.max_concurrent_requests ?? 100),
  });

  const saveMut = useMutation({
    mutationFn: () =>
      api.updateRouting({
        router: {
          routing_strategy: values.strategy as NonNullable<RoutingSettings["router"]>["routing_strategy"],
          num_retries: Number(values.numRetries),
          allowed_fails: Number(values.allowedFails),
          cooldown_time: Number(values.cooldown),
          fallbacks: values.fallbacks,
        },
        litellm: { drop_params: values.dropParams, request_timeout: Number(values.requestTimeout) },
        general: { max_concurrent_requests: Number(values.maxConcurrent) },
      }),
    onSuccess: () => {
      toast.success("Routing settings applied");
      qc.invalidateQueries({ queryKey: ["routing"] });
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Failed to save routing settings"),
  });

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="flex items-center justify-between text-sm">
            <span className="flex items-center gap-2">
              <Zap className="h-4 w-4" /> Router settings
            </span>
            {!readonly ? (
              <Button size="sm" onClick={() => saveMut.mutate()} disabled={saveMut.isPending}>
                <Save className="mr-1.5 h-3.5 w-3.5" /> {saveMut.isPending ? "Saving…" : "Save"}
              </Button>
            ) : null}
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="space-y-1.5">
            <Label>Routing strategy</Label>
            <Select value={values.strategy} onValueChange={(v) => setValues({ ...values, strategy: v })} disabled={readonly}>
              <SelectTrigger><SelectValue /></SelectTrigger>
              <SelectContent>
                {STRATEGIES.map((s) => (
                  <SelectItem key={s} value={s}>{s}</SelectItem>
                ))}
              </SelectContent>
            </Select>
            <p className="text-xs text-muted-foreground">
              {values.strategy === "simple-shuffle" && "Random choice among eligible deployments."}
              {values.strategy === "priority-based" && "Lowest priority number first; ties are shuffled."}
              {values.strategy === "round-robin" && "Rotate through deployments per alias in order."}
              {values.strategy === "weighted" && "Distribute by the weight field of each deployment."}
            </p>
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="space-y-1.5">
              <Label htmlFor="num-retries">num_retries</Label>
              <Input id="num-retries" type="number" value={values.numRetries} disabled={readonly} onChange={(e) => setValues({ ...values, numRetries: e.target.value })} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="allowed-fails">allowed_fails</Label>
              <Input id="allowed-fails" type="number" value={values.allowedFails} disabled={readonly} onChange={(e) => setValues({ ...values, allowedFails: e.target.value })} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="cooldown">cooldown_time (s)</Label>
              <Input id="cooldown" type="number" step="0.5" value={values.cooldown} disabled={readonly} onChange={(e) => setValues({ ...values, cooldown: e.target.value })} />
            </div>
          </div>

          <Separator />

          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <Label>Fallback chains</Label>
              {!readonly ? (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setValues({ ...values, fallbacks: [...values.fallbacks, { model: aliases[0] ?? "", fallbacks: [] }] })}
                  disabled={aliases.length === 0}
                >
                  <Plus className="mr-1 h-3.5 w-3.5" /> Add chain
                </Button>
              ) : null}
            </div>
            {values.fallbacks.length === 0 ? (
              <p className="rounded-md border border-dashed px-3 py-2.5 text-xs text-muted-foreground">
                No fallbacks configured. A chain maps an alias (or <span className="font-mono">*</span> for any) to
                other aliases attempted after its deployments fail.
              </p>
            ) : (
              <div className="space-y-2">
                {values.fallbacks.map((fb, i) => (
                  <div key={`${fb.model}-${i}`} className="rounded-md border p-2.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <Select
                        value={fb.model}
                        disabled={readonly}
                        onValueChange={(v) =>
                          setValues({
                            ...values,
                            fallbacks: values.fallbacks.map((f, j) => (j === i ? { ...f, model: v } : f)),
                          })
                        }
                      >
                        <SelectTrigger className="w-full sm:w-44"><SelectValue placeholder="alias" /></SelectTrigger>
                        <SelectContent>
                          {[...aliases, "*"].map((a) => (
                            <SelectItem key={a} value={a}>{a}</SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                      <Input
                        placeholder="fallback aliases, comma separated"
                        value={fb.fallbacks.join(", ")}
                        disabled={readonly}
                        className="min-w-40 flex-1"
                        onChange={(e) =>
                          setValues({
                            ...values,
                            fallbacks: values.fallbacks.map((f, j) =>
                              j === i
                                ? { ...f, fallbacks: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) }
                                : f,
                            ),
                          })
                        }
                      />
                      {!readonly ? (
                        <Button
                          variant="ghost"
                          size="icon"
                          onClick={() => setValues({ ...values, fallbacks: values.fallbacks.filter((_, j) => j !== i) })}
                          aria-label="Remove fallback chain"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </Button>
                      ) : null}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </CardContent>
      </Card>

      <div className="space-y-4">
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-sm">LiteLLM settings</CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex items-center justify-between rounded-md border px-3 py-2.5">
              <div>
                <Label className="text-sm font-normal">drop_params</Label>
                <p className="text-xs text-muted-foreground">Silently drop parameters the target provider does not support</p>
              </div>
              <Switch
                checked={values.dropParams}
                disabled={readonly}
                onCheckedChange={(v) => setValues({ ...values, dropParams: v })}
                id="drop-params"
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="request-timeout">request_timeout (s)</Label>
              <Input id="request-timeout" type="number" value={values.requestTimeout} disabled={readonly} onChange={(e) => setValues({ ...values, requestTimeout: e.target.value })} />
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-sm">General settings</CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="space-y-1.5">
              <Label htmlFor="max-concurrent">max_concurrent_requests</Label>
              <Input id="max-concurrent" type="number" value={values.maxConcurrent} disabled={readonly} onChange={(e) => setValues({ ...values, maxConcurrent: e.target.value })} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="default-max-tokens">default_max_tokens</Label>
              <Input id="default-max-tokens" type="number" value={String(settings.general?.default_max_tokens ?? 4096)} disabled />
            </div>
            <p className="flex items-start gap-2 text-xs text-muted-foreground">
              <Info className="mt-0.5 h-3 w-3 shrink-0" />
              Requests beyond the concurrency limit are shed with 429. default_max_tokens applies when an OpenAI
              client omits max_tokens against Anthropic upstreams.
            </p>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

function BreakerPanel({
  readonly,
  models,
}: {
  readonly: boolean;
  models: { id: string; alias: string; enabled: boolean; state: string }[];
}) {
  const qc = useQueryClient();
  const actionMut = useMutation({
    mutationFn: (vars: { action: "trip" | "recover"; deployment: string }) => api.healthAction(vars),
    onSuccess: (_r, vars) => {
      toast.success(vars.action === "trip" ? `Breaker opened for ${vars.deployment}` : `Breaker closed for ${vars.deployment}`);
      qc.invalidateQueries({ queryKey: ["models"] });
      qc.invalidateQueries({ queryKey: ["health"] });
      qc.invalidateQueries({ queryKey: ["overview"] });
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Action failed"),
  });

  return (
    <div>
      <SectionHeader
        title="Circuit breakers"
        description={
          readonly
            ? "Breaker state is exposed by the gateway health report."
            : "Open a breaker to watch traffic fail over; close it to restore the deployment."
        }
      />
      {models.length === 0 ? (
        <div className="mt-3">
          <EmptyState icon={<CircuitBoard className="h-6 w-6" />} title="No deployments" />
        </div>
      ) : (
        <Card className="mt-3">
          <CardContent className="p-0">
            <div className="overflow-x-auto">
              <Table className="min-w-[560px]">
              <TableHeader>
                <TableRow>
                  <TableHead>Deployment</TableHead>
                  <TableHead>Alias</TableHead>
                  <TableHead>State</TableHead>
                  <TableHead>Active</TableHead>
                  {!readonly ? <TableHead className="text-right">Drill</TableHead> : null}
                </TableRow>
              </TableHeader>
              <TableBody>
                {models.map((m) => (
                  <TableRow key={m.id}>
                    <TableCell className="font-mono text-xs">{m.id}</TableCell>
                    <TableCell className="text-sm">{m.alias}</TableCell>
                    <TableCell><StatusBadge state={m.state} /></TableCell>
                    <TableCell>
                      <Badge variant={m.enabled ? "secondary" : "outline"}>{m.enabled ? "enabled" : "disabled"}</Badge>
                    </TableCell>
                    {!readonly ? (
                      <TableCell className="text-right">
                        {m.state === "closed" ? (
                          <Button
                            variant="outline"
                            size="sm"
                            className="text-amber-700 dark:text-amber-400"
                            onClick={() => actionMut.mutate({ action: "trip", deployment: m.id })}
                            disabled={actionMut.isPending}
                          >
                            <Zap className="mr-1 h-3.5 w-3.5" /> Trip
                          </Button>
                        ) : (
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={() => actionMut.mutate({ action: "recover", deployment: m.id })}
                            disabled={actionMut.isPending}
                          >
                            <RotateCcw className="mr-1 h-3.5 w-3.5" /> Close
                          </Button>
                        )}
                      </TableCell>
                    ) : null}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}

export type { DeploymentWithStats };
