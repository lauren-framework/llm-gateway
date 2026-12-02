"use client";

/** Virtual keys: scoped API keys, reveal-once tokens, restrictions and usage. */

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertTriangle, Ban, CheckCircle2, Copy, KeyRound, Plus, ShieldCheck, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { Checkbox } from "@/components/ui/checkbox";
import { ScrollArea } from "@/components/ui/scroll-area";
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
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { api, formatDateTime, formatNumber, type VirtualKey } from "@/lib/console-client";
import { EmptyState, SectionHeader } from "../widgets";

export function KeysView() {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: ["keys"],
    queryFn: api.keys,
    refetchInterval: 5000,
  });
  const modelsQuery = useQuery({ queryKey: ["models"], queryFn: api.models, refetchInterval: 15000 });

  const aliases = [...new Set((modelsQuery.data?.data ?? []).map((d) => d.alias))];

  const [createOpen, setCreateOpen] = useState(false);
  const [name, setName] = useState("");
  const [admin, setAdmin] = useState(false);
  const [expiresAt, setExpiresAt] = useState("");
  const [selectedModels, setSelectedModels] = useState<string[]>([]);
  const [createdToken, setCreatedToken] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<VirtualKey | null>(null);

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["keys"] });
    qc.invalidateQueries({ queryKey: ["overview"] });
    qc.invalidateQueries({ queryKey: ["config"] });
  };

  const createMut = useMutation({
    mutationFn: () =>
      api.createKey({
        name: name.trim(),
        modelsAllowed: admin ? null : selectedModels,
        admin,
        expiresAt: expiresAt ? new Date(expiresAt).toISOString() : null,
      }),
    onSuccess: (result) => {
      setCreateOpen(false);
      setName("");
      setAdmin(false);
      setExpiresAt("");
      setSelectedModels([]);
      if (result.token) {
        setCreatedToken(result.token);
      }
      invalidate();
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Failed to create key"),
  });

  const toggleMut = useMutation({
    mutationFn: (vars: { key: VirtualKey; disabled: boolean }) => api.patchKey(vars.key.id, { disabled: vars.disabled }),
    onSuccess: (_r, vars) => {
      toast.success(vars.disabled ? `Key '${vars.key.name}' revoked` : `Key '${vars.key.name}' re-enabled`);
      invalidate();
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Failed to update key"),
  });

  const deleteMut = useMutation({
    mutationFn: (id: string) => api.deleteKey(id),
    onSuccess: () => {
      toast.success("Key deleted");
      setDeleting(null);
      invalidate();
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Failed to delete key"),
  });

  const readonly = data?.readonly ?? true;
  const rows = data?.data ?? [];
  const now = Date.now();

  return (
    <div className="space-y-5">
      <SectionHeader
        title="Virtual keys"
        description={
          readonly
            ? "Live mode: virtual keys live in the gateway YAML under general_settings.virtual_keys."
            : "Scoped credentials issued by the gateway. Key material is stored hashed and shown exactly once at creation."
        }
        actions={
          !readonly ? (
            <Button onClick={() => setCreateOpen(true)}>
              <Plus className="mr-2 h-4 w-4" /> Create key
            </Button>
          ) : null
        }
      />

      {isLoading ? (
        <Skeleton className="h-64 w-full" />
      ) : rows.length === 0 ? (
        <EmptyState icon={<KeyRound className="h-6 w-6" />} title="No virtual keys" />
      ) : (
        <Card>
          <CardContent className="p-0">
            <div className="overflow-x-auto">
              <Table className="min-w-[780px]">
                <TableHeader>
                  <TableRow>
                    <TableHead>Name</TableHead>
                    <TableHead>Token</TableHead>
                    <TableHead>Model restrictions</TableHead>
                    <TableHead>Capabilities</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Expires</TableHead>
                    <TableHead className="text-right">Requests</TableHead>
                    <TableHead className="text-right">Tokens</TableHead>
                    {!readonly ? <TableHead className="text-right">Actions</TableHead> : null}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((k) => {
                    const expired = k.expiresAt != null && new Date(k.expiresAt).getTime() < now;
                    return (
                      <TableRow key={k.id} className={k.disabled || expired ? "opacity-60" : undefined}>
                        <TableCell className="font-medium">{k.name}</TableCell>
                        <TableCell className="font-mono text-xs text-muted-foreground">{k.tokenPreview}</TableCell>
                        <TableCell>
                          {k.modelsAllowed && k.modelsAllowed.length > 0 ? (
                            <div className="flex max-w-52 flex-wrap gap-1">
                              {k.modelsAllowed.map((m) => (
                                <Badge key={m} variant="secondary" className="font-mono text-[10px]">{m}</Badge>
                              ))}
                            </div>
                          ) : (
                            <span className="text-xs text-muted-foreground">all models</span>
                          )}
                        </TableCell>
                        <TableCell>
                          {k.admin ? (
                            <Badge variant="outline" className="gap-1 border-violet-500/40 text-violet-700 dark:text-violet-400">
                              <ShieldCheck className="h-3 w-3" /> admin
                            </Badge>
                          ) : (
                            <Badge variant="outline" className="text-muted-foreground">scoped</Badge>
                          )}
                        </TableCell>
                        <TableCell>
                          {k.disabled ? (
                            <Badge variant="outline" className="gap-1 border-red-500/40 text-red-700 dark:text-red-400">
                              <Ban className="h-3 w-3" /> revoked
                            </Badge>
                          ) : expired ? (
                            <Badge variant="outline" className="gap-1 border-amber-500/40 text-amber-700 dark:text-amber-400">
                              <AlertTriangle className="h-3 w-3" /> expired
                            </Badge>
                          ) : (
                            <Badge variant="outline" className="gap-1 border-emerald-500/40 text-emerald-700 dark:text-emerald-400">
                              <CheckCircle2 className="h-3 w-3" /> active
                            </Badge>
                          )}
                        </TableCell>
                        <TableCell className="whitespace-nowrap text-xs">
                          {k.expiresAt ? formatDateTime(new Date(k.expiresAt).getTime()) : "never"}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">{formatNumber(k.requestCount)}</TableCell>
                        <TableCell className="whitespace-nowrap text-right font-mono text-xs">
                          {formatNumber(k.tokensIn)} in / {formatNumber(k.tokensOut)} out
                        </TableCell>
                        {!readonly ? (
                          <TableCell className="text-right">
                            <div className="flex items-center justify-end gap-1">
                              <Switch
                                checked={!k.disabled}
                                onCheckedChange={(v) => toggleMut.mutate({ key: k, disabled: !v })}
                                aria-label={`Toggle key ${k.name}`}
                              />
                              <Button
                                variant="ghost"
                                size="icon"
                                className="size-10 text-red-600 hover:text-red-700 sm:size-9"
                                onClick={() => setDeleting(k)}
                                aria-label={`Delete key ${k.name}`}
                              >
                                <Trash2 className="h-4 w-4 sm:h-3.5 sm:w-3.5" />
                              </Button>
                            </div>
                          </TableCell>
                        ) : null}
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
            <p className="border-t px-4 py-2 text-center text-xs text-muted-foreground sm:hidden">
              Swipe horizontally to see all columns
            </p>
          </CardContent>
        </Card>
      )}

      {/* Create dialog */}
      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Create virtual key</DialogTitle>
            <DialogDescription>
              Restrict which model aliases the key may call. Admin keys can also reach operational endpoints.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-3 py-1">
            <div className="space-y-1.5">
              <Label htmlFor="key-name">Key name</Label>
              <Input
                id="key-name"
                placeholder="team-b"
                value={name}
                onChange={(e) => setName(e.target.value)}
                autoFocus
              />
            </div>
            <div className="flex items-center justify-between rounded-md border px-3 py-2">
              <div>
                <Label className="text-sm font-normal">Admin key</Label>
                <p className="text-xs text-muted-foreground">Can access /config, /metrics and reload</p>
              </div>
              <Switch
                checked={admin}
                onCheckedChange={(v) => {
                  setAdmin(v);
                  if (v) setSelectedModels([]);
                }}
                id="key-admin"
              />
            </div>
            {!admin ? (
              <div className="space-y-1.5">
                <Label>Model restrictions</Label>
                <ScrollArea className="max-h-36 rounded-md border p-2">
                  {aliases.length === 0 ? (
                    <p className="px-2 py-1.5 text-xs text-muted-foreground">No aliases configured</p>
                  ) : (
                    <div className="space-y-1.5">
                      {aliases.map((alias) => (
                        <label
                          key={alias}
                          className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-accent"
                        >
                          <Checkbox
                            checked={selectedModels.includes(alias)}
                            onCheckedChange={(checked) =>
                              setSelectedModels(
                                checked ? [...selectedModels, alias] : selectedModels.filter((m) => m !== alias),
                              )
                            }
                          />
                          <span className="font-mono text-xs">{alias}</span>
                        </label>
                      ))}
                    </div>
                  )}
                </ScrollArea>
                <p className="text-xs text-muted-foreground">
                  Leave empty to allow every alias. Requests to restricted aliases are rejected with 403.
                </p>
              </div>
            ) : null}
            <div className="space-y-1.5">
              <Label htmlFor="key-expiry">Expiry (optional)</Label>
              <Input id="key-expiry" type="datetime-local" value={expiresAt} onChange={(e) => setExpiresAt(e.target.value)} />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setCreateOpen(false)}>Cancel</Button>
            <Button onClick={() => createMut.mutate()} disabled={createMut.isPending}>
              {createMut.isPending ? "Creating…" : "Create key"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Reveal token once */}
      <Dialog open={createdToken !== null} onOpenChange={(open) => !open && setCreatedToken(null)}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <KeyRound className="h-4 w-4" /> Key created
            </DialogTitle>
            <DialogDescription>
              Copy the token now — the gateway stores only its SHA-256 hash and it will never be shown again.
            </DialogDescription>
          </DialogHeader>
          <div className="flex items-center gap-2 rounded-md border bg-muted/50 px-3 py-2.5">
            <code className="min-w-0 flex-1 overflow-x-auto font-mono text-sm break-all">{createdToken}</code>
            <Button
              variant="outline"
              size="icon"
              className="size-10 shrink-0 sm:size-9"
              onClick={() => {
                if (createdToken) {
                  void navigator.clipboard.writeText(createdToken);
                  toast.success("Token copied to clipboard");
                }
              }}
              aria-label="Copy token"
            >
              <Copy className="h-4 w-4" />
            </Button>
          </div>
          <DialogFooter>
            <Button onClick={() => setCreatedToken(null)}>Done</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Delete confirm */}
      <AlertDialog open={deleting !== null} onOpenChange={(open) => !open && setDeleting(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 text-red-600" /> Delete virtual key?
            </AlertDialogTitle>
            <AlertDialogDescription>
              Key <strong>{deleting?.name}</strong> ({deleting?.tokenPreview}) will be removed permanently.
              Clients using it will start receiving 401 immediately. Prefer revoking (toggle off) to keep the audit trail.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              className="bg-red-600 text-white hover:bg-red-700"
              onClick={() => deleting && deleteMut.mutate(deleting.id)}
            >
              Delete key
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
