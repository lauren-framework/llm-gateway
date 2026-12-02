"use client";

/** Console entry: session gate + providers + active view switch. */

import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ThemeProvider } from "next-themes";
import { Loader2 } from "lucide-react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { api, type SessionInfo } from "@/lib/console-client";
import { useConsoleUi } from "@/lib/console-store";
import { LoginScreen } from "./login-screen";
import { ConsoleShell } from "./shell";
import { DashboardView } from "./views/dashboard";
import { ModelsView } from "./views/models";
import { KeysView } from "./views/keys";
import { RoutingView } from "./views/routing";
import { MetricsView } from "./views/metrics";
import { HealthView } from "./views/health";
import { LogsView } from "./views/logs";
import { ConfigView } from "./views/config";
import { SettingsView } from "./views/settings";

export function ConsoleApp() {
  const sessionQuery = useQuery({
    queryKey: ["session"],
    queryFn: api.session,
    staleTime: 60_000,
    retry: 1,
  });

  if (sessionQuery.isLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background">
        <div className="flex items-center gap-2 text-muted-foreground">
          <Loader2 className="h-5 w-5 animate-spin" />
          <span className="text-sm">Restoring console session…</span>
        </div>
      </div>
    );
  }

  const session: SessionInfo | null = sessionQuery.data?.connected ? sessionQuery.data : null;
  if (!session) {
    return <LoginScreen />;
  }

  return <ConsoleShell session={session}><ActiveView session={session} /></ConsoleShell>;
}

function ActiveView({ session }: { session: SessionInfo }) {
  const view = useConsoleUi((s) => s.view);
  const memo = useMemo(() => {
    switch (view) {
      case "models":
        return <ModelsView />;
      case "keys":
        return <KeysView />;
      case "routing":
        return <RoutingView />;
      case "metrics":
        return <MetricsView />;
      case "health":
        return <HealthView />;
      case "logs":
        return <LogsView />;
      case "config":
        return <ConfigView />;
      case "settings":
        return (
          <SettingsView
            session={{ mode: session.mode ?? "demo", base: session.base ?? null, connectedAt: session.connectedAt }}
          />
        );
      default:
        return <DashboardView />;
    }
  }, [view, session.mode, session.base, session.connectedAt]);
  return memo;
}

export default function ConsoleRoot() {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            retry: 1,
            refetchOnWindowFocus: false,
          },
        },
      }),
  );

  return (
    <QueryClientProvider client={queryClient}>
      <ThemeProvider attribute="class" defaultTheme="dark" enableSystem disableTransitionOnChange>
        <ConsoleApp />
      </ThemeProvider>
    </QueryClientProvider>
  );
}
