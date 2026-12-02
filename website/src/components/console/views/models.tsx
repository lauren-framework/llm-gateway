"use client";

/** Models & deployments: aliases, upstreams, priority/weight, stats, CRUD (demo mode). */

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertTriangle, Boxes, Info, Pencil, Plus, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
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
import { api, formatMs, formatNumber, type DeploymentWithStats } from "@/lib/console-client";
import type { ProviderType } from "@/lib/sim/types";
import { EmptyState, HttpBadge, SectionHeader, StatusBadge } from "../widgets";

interface FormState {
  alias: string;
  provider: ProviderType;
  upstreamModel: string;
  apiBase: string;
  priority: string;
  weight: string;
  timeout: string;
  verify: boolean;
}

const emptyForm: FormState = {
  alias: "",
  provider: "anthropic",
  upstreamModel: "",
  apiBase: "",
  priority: "0",
  weight: "1",
  timeout: "300",
  verify: true,
};

export function ModelsView() {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: ["models"],
    queryFn: api.models,
    refetchInterval: 5000,
  });

  const [createOpen, setCreateOpen] = useState(false);
  const [editing, setEditing] = useState<DeploymentWithStats | null>(null);
  const [deleting, setDeleting] = useState<DeploymentWithStats | null>(null);
  const [form, setForm] = useState<FormState>(emptyForm);

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["models"] });
    qc.invalidateQueries({ queryKey: ["overview"] });
  };

  const createMut = useMutation({
    mutationFn: () =>
      api.addModel({
        alias: form.alias.trim(),
        provider: form.provider,
        upstreamModel: form.upstreamModel.trim(),
        apiBase: form.apiBase.trim(),
        priority: Number(form.priority) || 0,
        weight: Number(form.weight) || 1,
        timeout: Number(form.timeout) || 300,
        verify: form.verify,
      }),
    onSuccess: () => {
      toast.success(`Deployment added for alias '${form.alias.trim()}'`);
      setCreateOpen(false);
      setForm(emptyForm);
      invalidate();
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Failed to add deployment"),
  });

  const patchMut = useMutation({
    mutationFn: (vars: { id: string; patch: Partial<DeploymentWithStats> }) => api.patchModel(vars.id, vars.patch),
    onSuccess: () => {
      toast.success("Deployment updated");
      setEditing(null);
      invalidate();
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Failed to update deployment"),
  });

  const deleteMut = useMutation({
    mutationFn: (id: string) => api.deleteModel(id),
    onSuccess: () => {
      toast.success("Deployment removed");
      setDeleting(null);
      invalidate();
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Failed to remove deployment"),
  });

  const toggleMut = useMutation({
    mutationFn: (vars: { id: string; enabled: boolean }) => api.patchModel(vars.id, { enabled: vars.enabled }),
    onSuccess: () => invalidate(),
    onError: (e) => toast.error(e instanceof Error ? e.message : "Failed to toggle deployment"),
  });

  const readonly = data?.readonly ?? true;
  const rows = data?.data ?? [];
  const aliasCount = new Set(rows.map((r) => r.alias)).size;

  return (
    <div className="space-y-5">
      <SectionHeader
        title="Model catalog"
        description={
          readonly
            ? "Live mode: the gateway catalog is defined by its YAML config (see Configuration view)."
            : `${aliasCount} model aliases · ${rows.length} deployments. Edit routing parameters inline; changes take effect immediately.`
        }
        actions={
          !readonly ? (
            <Button
              onClick={() => {
                setForm(emptyForm);
                setCreateOpen(true);
              }}
            >
              <Plus className="mr-2 h-4 w-4" /> Add deployment
            </Button>
          ) : null
        }
      />

      {isLoading ? (
        <Skeleton className="h-64 w-full" />
      ) : rows.length === 0 ? (
        <EmptyState
          icon={<Boxes className="h-6 w-6" />}
          title="No deployments to show"
          description="In live mode the console reads the gateway config; the catalog appears in the Configuration view."
        />
      ) : (
        <Card>
          <CardContent className="p-0">
            <div className="overflow-x-auto">
              <Table className="min-w-[920px]">
                <TableHeader>
                  <TableRow>
                    <TableHead>Alias</TableHead>
                    <TableHead>Deployment</TableHead>
                    <TableHead>Upstream</TableHead>
                    <TableHead>API base</TableHead>
                    <TableHead className="text-right">Priority</TableHead>
                    <TableHead className="text-right">Weight</TableHead>
                    <TableHead className="text-right">Timeout</TableHead>
                    <TableHead>Breaker</TableHead>
                    <TableHead className="text-right">1h requests</TableHead>
                    <TableHead className="text-right">p95</TableHead>
                    <TableHead>Active</TableHead>
                    {!readonly ? <TableHead className="text-right">Actions</TableHead> : null}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((d) => (
                    <TableRow key={d.id}>
                      <TableCell className="whitespace-nowrap font-medium">{d.alias}</TableCell>
                      <TableCell className="whitespace-nowrap">
                        <Badge variant="secondary" className="font-mono text-[11px]">{d.provider}</Badge>
                      </TableCell>
                      <TableCell className="whitespace-nowrap font-mono text-xs">{d.upstreamModel}</TableCell>
                      <TableCell className="max-w-44 truncate font-mono text-xs text-muted-foreground" title={d.apiBase}>
                        {d.apiBase}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{d.priority}</TableCell>
                      <TableCell className="text-right tabular-nums">{d.weight}</TableCell>
                      <TableCell className="text-right tabular-nums">{d.timeout}s</TableCell>
                      <TableCell>
                        <StatusBadge state={d.state} />
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        <span className="inline-flex items-center gap-1.5">
                          {formatNumber(d.stats.total)}
                          {d.stats.err > 0 ? <HttpBadge status={500} /> : null}
                        </span>
                        <span className="block text-[10px] text-muted-foreground">{d.stats.err} failed</span>
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs">{formatMs(d.stats.p95)}</TableCell>
                      <TableCell>
                        <Switch
                          checked={d.enabled}
                          disabled={readonly}
                          onCheckedChange={(v) => toggleMut.mutate({ id: d.id, enabled: v })}
                          aria-label={`Toggle deployment ${d.id}`}
                        />
                      </TableCell>
                      {!readonly ? (
                        <TableCell className="text-right">
                          <div className="flex justify-end gap-1">
                            <Button variant="ghost" size="icon" className="size-10 sm:size-9" onClick={() => setEditing(d)} aria-label={`Edit ${d.id}`}>
                              <Pencil className="h-4 w-4 sm:h-3.5 sm:w-3.5" />
                            </Button>
                            <Button
                              variant="ghost"
                              size="icon"
                              className="size-10 text-red-600 hover:text-red-700 sm:size-9"
                              onClick={() => setDeleting(d)}
                              aria-label={`Delete ${d.id}`}
                            >
                              <Trash2 className="h-4 w-4 sm:h-3.5 sm:w-3.5" />
                            </Button>
                          </div>
                        </TableCell>
                      ) : null}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
            <p className="border-t px-4 py-2 text-center text-xs text-muted-foreground sm:hidden">
              Swipe horizontally to see all columns
            </p>
          </CardContent>
        </Card>
      )}

      <Card>
        <CardContent className="flex items-start gap-2.5 px-4 py-3 text-xs text-muted-foreground">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>
            Alias vs deployment: one <strong>alias</strong> (model name exposed to clients) can have several
            <strong> deployments</strong> (provider + upstream model + API base). The router picks a deployment per
            request using the routing strategy, honours priority and weight, and fails over when a breaker trips.
            API keys are stored redacted — the gateway never returns key material.
          </span>
        </CardContent>
      </Card>

      {/* Create dialog */}
      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Add deployment</DialogTitle>
            <DialogDescription>
              Register an upstream deployment for a model alias. Multiple deployments per alias enable failover.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-3 py-1">
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label htmlFor="alias">Model alias (model_name)</Label>
                <Input
                  id="alias"
                  placeholder="gpt-6-luna"
                  value={form.alias}
                  onChange={(e) => setForm({ ...form, alias: e.target.value })}
                />
              </div>
              <div className="space-y-1.5">
                <Label>Provider</Label>
                <Select value={form.provider} onValueChange={(v) => setForm({ ...form, provider: v as ProviderType })}>
                  <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="anthropic">anthropic</SelectItem>
                    <SelectItem value="openai">openai</SelectItem>
                    <SelectItem value="openai_compatible">openai_compatible</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="upstream">Upstream model</Label>
              <Input
                id="upstream"
                placeholder="gpt-6-luna"
                value={form.upstreamModel}
                onChange={(e) => setForm({ ...form, upstreamModel: e.target.value })}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="apiBase">API base</Label>
              <Input
                id="apiBase"
                placeholder="http://127.0.0.1:18765"
                value={form.apiBase}
                onChange={(e) => setForm({ ...form, apiBase: e.target.value })}
              />
            </div>
            <div className="grid grid-cols-3 gap-3">
              <div className="space-y-1.5">
                <Label htmlFor="priority">Priority</Label>
                <Input id="priority" type="number" value={form.priority} onChange={(e) => setForm({ ...form, priority: e.target.value })} />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="weight">Weight</Label>
                <Input id="weight" type="number" value={form.weight} onChange={(e) => setForm({ ...form, weight: e.target.value })} />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="timeout">Timeout (s)</Label>
                <Input id="timeout" type="number" value={form.timeout} onChange={(e) => setForm({ ...form, timeout: e.target.value })} />
              </div>
            </div>
            <div className="flex items-center justify-between rounded-md border px-3 py-2">
              <Label htmlFor="verify" className="text-sm font-normal">Verify upstream TLS certificate</Label>
              <Switch id="verify" checked={form.verify} onCheckedChange={(v) => setForm({ ...form, verify: v })} />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setCreateOpen(false)}>Cancel</Button>
            <Button onClick={() => createMut.mutate()} disabled={createMut.isPending}>
              {createMut.isPending ? "Adding…" : "Add deployment"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Edit dialog */}
      {editing ? (
        <Dialog open onOpenChange={(open) => !open && setEditing(null)}>
          <DialogContent className="sm:max-w-lg">
            <DialogHeader>
              <DialogTitle className="font-mono text-base">{editing.id}</DialogTitle>
              <DialogDescription>Routing parameters for this deployment.</DialogDescription>
            </DialogHeader>
            <EditForm
              initial={editing}
              busy={patchMut.isPending}
              onSubmit={(patch) => patchMut.mutate({ id: editing.id, patch })}
              onCancel={() => setEditing(null)}
            />
          </DialogContent>
        </Dialog>
      ) : null}

      {/* Delete confirm */}
      <AlertDialog open={deleting !== null} onOpenChange={(open) => !open && setDeleting(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 text-red-600" /> Remove deployment?
            </AlertDialogTitle>
            <AlertDialogDescription>
              <span className="font-mono">{deleting?.id}</span> will stop receiving traffic for alias{" "}
              <span className="font-mono">{deleting?.alias}</span>. The gateway refuses to remove the last
              deployment of an alias.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              className="bg-red-600 text-white hover:bg-red-700"
              onClick={() => deleting && deleteMut.mutate(deleting.id)}
            >
              Remove
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

function EditForm({
  initial,
  busy,
  onSubmit,
  onCancel,
}: {
  initial: DeploymentWithStats;
  busy: boolean;
  onSubmit: (patch: Partial<DeploymentWithStats>) => void;
  onCancel: () => void;
}) {
  const [priority, setPriority] = useState(String(initial.priority));
  const [weight, setWeight] = useState(String(initial.weight));
  const [timeout, setTimeout_] = useState(String(initial.timeout));
  const [apiBase, setApiBase] = useState(initial.apiBase);
  const [verify, setVerify] = useState(initial.verify);

  return (
    <div className="grid gap-3 py-1">
      <div className="space-y-1.5">
        <Label htmlFor="edit-api-base">API base</Label>
        <Input id="edit-api-base" value={apiBase} onChange={(e) => setApiBase(e.target.value)} />
      </div>
      <div className="grid grid-cols-3 gap-3">
        <div className="space-y-1.5">
          <Label htmlFor="edit-priority">Priority</Label>
          <Input id="edit-priority" type="number" value={priority} onChange={(e) => setPriority(e.target.value)} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="edit-weight">Weight</Label>
          <Input id="edit-weight" type="number" value={weight} onChange={(e) => setWeight(e.target.value)} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="edit-timeout">Timeout (s)</Label>
          <Input id="edit-timeout" type="number" value={timeout} onChange={(e) => setTimeout_(e.target.value)} />
        </div>
      </div>
      <div className="flex items-center justify-between rounded-md border px-3 py-2">
        <Label htmlFor="edit-verify" className="text-sm font-normal">Verify upstream TLS certificate</Label>
        <Switch id="edit-verify" checked={verify} onCheckedChange={setVerify} />
      </div>
      <DialogFooter>
        <Button variant="outline" onClick={onCancel}>Cancel</Button>
        <Button
          disabled={busy}
          onClick={() =>
            onSubmit({
              priority: Number(priority) || 0,
              weight: Number(weight) || 1,
              timeout: Number(timeout) || 300,
              apiBase,
              verify,
            })
          }
        >
          {busy ? "Saving…" : "Save changes"}
        </Button>
      </DialogFooter>
    </div>
  );
}
