"use client";

/** Configuration: redacted snapshot, YAML source (demo) and hot reload. */

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertTriangle, Check, FileWarning, Info, KeyRound, RefreshCw, Save, Upload } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { Separator } from "@/components/ui/separator";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api } from "@/lib/console-client";
import { EmptyState, SectionHeader } from "../widgets";

export function ConfigView() {
  const qc = useQueryClient();
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ["config"],
    queryFn: api.config,
    refetchInterval: 10000,
  });

  const reloadMut = useMutation({
    mutationFn: api.reloadConfig,
    onSuccess: (result) => {
      toast.success(`Configuration reloaded — snapshot ${result.version ?? "bumped"} active (${result.models ?? "?"} aliases)`);
      qc.invalidateQueries({ queryKey: ["config"] });
      qc.invalidateQueries({ queryKey: ["overview"] });
      qc.invalidateQueries({ queryKey: ["models"] });
      qc.invalidateQueries({ queryKey: ["routing"] });
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Reload failed"),
  });

  if (isError) {
    return (
      <EmptyState
        icon={<AlertTriangle className="h-6 w-6" />}
        title="Configuration unavailable"
        description={error instanceof Error ? error.message : "The gateway did not respond"}
      />
    );
  }

  const readonly = data?.readonly ?? true;
  const snapshot = data?.snapshot;

  return (
    <div className="space-y-5">
      <SectionHeader
        title="Configuration"
        description={
          readonly
            ? "Redacted snapshot served by the live gateway. API keys never appear — in any form."
            : "Edit the YAML source, validate + store it, then reload: the gateway swaps in a fresh immutable snapshot atomically."
        }
        actions={
          <Button onClick={() => reloadMut.mutate()} disabled={reloadMut.isPending}>
            {reloadMut.isPending ? <RefreshCw className="mr-2 h-4 w-4 animate-spin" /> : <Upload className="mr-2 h-4 w-4" />}
            {reloadMut.isPending ? "Reloading…" : "Reload config"}
          </Button>
        }
      />

      {isLoading ? (
        <Skeleton className="h-96 w-full" />
      ) : (
        <Tabs defaultValue="snapshot">
          <TabsList>
            <TabsTrigger value="snapshot">Snapshot</TabsTrigger>
            <TabsTrigger value="yaml" disabled={data?.yaml == null}>
              YAML source {data?.yaml != null ? <UnsavedMark /> : null}
            </TabsTrigger>
            <TabsTrigger value="secrets">Secret handling</TabsTrigger>
          </TabsList>

          <TabsContent value="snapshot" className="mt-4 space-y-4">
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <Badge variant="outline" className="font-mono">{snapshot?.version ?? "—"}</Badge>
              <Badge variant="secondary" className="font-mono text-[11px]">{snapshot?.source ?? ""}</Badge>
              <span className="text-xs text-muted-foreground">
                {snapshot?.model_list.length ?? 0} deployments · {snapshot?.general_settings.virtual_keys.length ?? 0} virtual keys
              </span>
            </div>

            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">model_list</CardTitle>
              </CardHeader>
              <CardContent>
                <pre className="overflow-auto rounded-md bg-muted/60 p-4 font-mono text-[11px] leading-relaxed">
                  {JSON.stringify(snapshot?.model_list ?? [], null, 2)}
                </pre>
              </CardContent>
            </Card>

            <div className="grid gap-4 lg:grid-cols-2">
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm">router_settings</CardTitle>
                </CardHeader>
                <CardContent>
                  <pre className="overflow-auto rounded-md bg-muted/60 p-4 font-mono text-[11px] leading-relaxed">
                    {JSON.stringify(snapshot?.router_settings ?? {}, null, 2)}
                  </pre>
                </CardContent>
              </Card>
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm">litellm_settings</CardTitle>
                </CardHeader>
                <CardContent>
                  <pre className="overflow-auto rounded-md bg-muted/60 p-4 font-mono text-[11px] leading-relaxed">
                    {JSON.stringify(snapshot?.litellm_settings ?? {}, null, 2)}
                  </pre>
                </CardContent>
              </Card>
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm">general_settings</CardTitle>
                </CardHeader>
                <CardContent>
                  <pre className="overflow-auto rounded-md bg-muted/60 p-4 font-mono text-[11px] leading-relaxed">
                    {JSON.stringify(snapshot?.general_settings ?? {}, null, 2)}
                  </pre>
                </CardContent>
              </Card>
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm">database</CardTitle>
                </CardHeader>
                <CardContent>
                  <pre className="overflow-auto rounded-md bg-muted/60 p-4 font-mono text-[11px] leading-relaxed">
                    {JSON.stringify(snapshot?.database ?? {}, null, 2)}
                  </pre>
                </CardContent>
              </Card>
            </div>
          </TabsContent>

          <TabsContent value="yaml" className="mt-4">
            <YamlEditor key={data?.yaml ?? "none"} serverYaml={data?.yaml ?? ""} readonly={readonly} />
          </TabsContent>

          <TabsContent value="secrets" className="mt-4">
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="flex items-center gap-2 text-sm">
                  <KeyRound className="h-4 w-4" /> How the gateway handles secrets
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3 text-sm">
                <p className="text-muted-foreground">
                  Credential material never appears in API responses, logs or the console. The snapshot renders every
                  key as <span className="font-mono text-xs">**********</span>, and the request log persists none.
                </p>
                <Separator />
                <ul className="list-inside list-disc space-y-1.5 text-muted-foreground">
                  <li>
                    <span className="font-mono text-xs text-foreground">os.environ/NAME</span> — resolved at startup;
                    the gateway fails fast if the variable is missing.
                  </li>
                  <li>
                    <span className="font-mono text-xs text-foreground">$VAR</span> and{" "}
                    <span className="font-mono text-xs text-foreground">${"{VAR:-default}"}</span> — interpolation
                    applied across the whole YAML file.
                  </li>
                  <li>Virtual keys are stored hashed (SHA-256); raw tokens are shown exactly once at creation.</li>
                  <li>
                    <span className="font-mono text-xs text-foreground">/config</span> output is fully redacted before
                    serialization — including nested headers.
                  </li>
                </ul>
              </CardContent>
            </Card>
          </TabsContent>
        </Tabs>
      )}
    </div>
  );
}

/** Draft marker + editor state live together; resets when the server YAML changes (keyed remount). */
function UnsavedMark() {
  return <span className="ml-1 text-amber-600">•</span>;
}

function YamlEditor({
  serverYaml,
  readonly,
}: {
  serverYaml: string;
  readonly: boolean;
}) {
  const qc = useQueryClient();
  const [draft, setDraft] = useState<string | null>(null);
  const dirty = draft != null;

  const saveMut = useMutation({
    mutationFn: () => api.saveYaml(draft ?? serverYaml),
    onSuccess: () => {
      toast.success("YAML validated and stored — use Reload to activate it as a new snapshot");
      qc.invalidateQueries({ queryKey: ["config"] });
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Validation failed"),
  });

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
        <span className="flex items-center gap-1.5">
          <Info className="h-3.5 w-3.5" />
          Stored YAML is validated on save (structure, tabs, quoting, required sections) and re-validated on reload.
        </span>
        <span className="flex items-center gap-3">
          {dirty ? (
            <span className="flex items-center gap-1.5 text-amber-600 dark:text-amber-400">
              <FileWarning className="h-3.5 w-3.5" /> Unsaved edits
            </span>
          ) : (
            <span className="flex items-center gap-1.5 text-emerald-600 dark:text-emerald-400">
              <Check className="h-3.5 w-3.5" /> In sync
            </span>
          )}
          {!readonly ? (
            <Button variant="outline" size="sm" onClick={() => saveMut.mutate()} disabled={saveMut.isPending || !dirty}>
              {saveMut.isPending ? <RefreshCw className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : <Save className="mr-1.5 h-3.5 w-3.5" />}
              Validate & store
            </Button>
          ) : null}
        </span>
      </div>
      <textarea
        className="h-[55vh] w-full resize-y rounded-md border bg-muted/40 p-3 font-mono text-xs leading-relaxed outline-none focus:ring-1 focus:ring-ring disabled:cursor-not-allowed disabled:opacity-70 sm:h-[480px] sm:p-4"
        value={draft ?? serverYaml}
        spellCheck={false}
        readOnly={readonly}
        onChange={(e) => setDraft(e.target.value)}
        aria-label="YAML configuration source"
      />
      <p className="text-xs text-muted-foreground">
        Reload semantics: the config manager builds a new validated snapshot and atomically replaces the active
        one — in-flight requests finish on the old snapshot, never a half-updated state.
      </p>
    </div>
  );
}
