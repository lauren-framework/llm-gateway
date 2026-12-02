"use client";

/** Console shell: sidebar navigation, topbar with gateway vitals, view switch. */

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { useTheme } from "next-themes";
import { toast } from "sonner";
import {
  Activity,
  Boxes,
  CircuitBoard,
  Cog as ConfigIcon,
  Cpu,
  FlaskConical,
  Gauge,
  KeyRound,
  LogOut,
  Menu,
  Moon,
  Radio,
  ScrollText,
  Settings as SettingsIcon,
  Sun,
  Wifi,
  Zap,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { api, formatUptime, type SessionInfo } from "@/lib/console-client";
import { useConsoleUi, type ViewId } from "@/lib/console-store";
import { cn } from "@/lib/utils";
import { StatusBadge, LiveDot } from "./widgets";

const NAV: { id: ViewId; label: string; icon: typeof Activity; group: string }[] = [
  { id: "dashboard", label: "Dashboard", icon: Gauge, group: "Observe" },
  { id: "metrics", label: "Metrics", icon: Cpu, group: "Observe" },
  { id: "logs", label: "Request logs", icon: ScrollText, group: "Observe" },
  { id: "health", label: "Health & breakers", icon: CircuitBoard, group: "Observe" },
  { id: "models", label: "Models & deployments", icon: Boxes, group: "Manage" },
  { id: "routing", label: "Routing & reliability", icon: Zap, group: "Manage" },
  { id: "keys", label: "Virtual keys", icon: KeyRound, group: "Manage" },
  { id: "config", label: "Configuration", icon: ConfigIcon, group: "Manage" },
  { id: "settings", label: "Console settings", icon: SettingsIcon, group: "Manage" },
];

const TITLES: Record<ViewId, { title: string; caption: string }> = {
  dashboard: { title: "Dashboard", caption: "Live gateway vitals over the last hour" },
  models: { title: "Models & deployments", caption: "Aliases, upstream deployments, priority and weight" },
  keys: { title: "Virtual keys", caption: "Scoped API keys with model restrictions and expiry" },
  routing: { title: "Routing & reliability", caption: "Strategy, retries, fallbacks, breakers and limits" },
  metrics: { title: "Metrics", caption: "Prometheus exposition from the gateway" },
  health: { title: "Health & circuit breakers", caption: "Probes, deployment state and failure drills" },
  logs: { title: "Request logs", caption: "Operational metadata only — prompts are never recorded" },
  config: { title: "Configuration", caption: "Redacted snapshot, YAML source and hot reload" },
  settings: { title: "Console settings", caption: "Connection, appearance and session" },
};

export function ConsoleShell({ session, children }: { session: SessionInfo; children: React.ReactNode }) {
  const { view, setView, sidebarOpen, setSidebarOpen } = useConsoleUi();
  const router = useRouter();
  const { theme, setTheme } = useTheme();
  const isDemo = session.mode === "demo";

  const overview = useQuery({
    queryKey: ["overview", "topbar"],
    queryFn: api.overview,
    refetchInterval: 4000,
  });

  // Keep React Query resilient: surface persistent failures once.
  useEffect(() => {
    if (overview.isError) {
      const message = overview.error instanceof Error ? overview.error.message : "gateway unreachable";
      toast.error(message);
    }
  }, [overview.isError, overview.error]);

  async function disconnect() {
    await api.disconnect();
    toast.success("Disconnected from gateway");
    router.refresh();
  }

  const health = overview.data?.overallHealth ?? "unknown";
  const navList = (
    <nav className="flex flex-1 flex-col gap-6 overflow-y-auto px-3 py-4">
      {["Observe", "Manage"].map((group) => (
        <div key={group}>
          <p className="mb-1.5 px-2 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
            {group}
          </p>
          <div className="space-y-0.5">
            {NAV.filter((n) => n.group === group).map((item) => {
              const active = view === item.id;
              return (
                <button
                  key={item.id}
                  onClick={() => {
                    setView(item.id);
                    setSidebarOpen(false);
                  }}
                  className={cn(
                    "flex w-full items-center gap-2.5 rounded-md px-2 py-2.5 text-sm transition-colors lg:py-2",
                    active
                      ? "bg-primary/10 font-medium text-primary"
                      : "text-muted-foreground hover:bg-accent hover:text-foreground",
                  )}
                  aria-current={active ? "page" : undefined}
                >
                  <item.icon className="h-4 w-4 shrink-0" />
                  {item.label}
                </button>
              );
            })}
          </div>
        </div>
      ))}
      <Separator />
      <div className="px-2 pb-2 text-xs text-muted-foreground">
        <p className="font-medium text-foreground">LLM Gateway Console</p>
        <p className="mt-0.5">v1.1.0 · for gateway v1.0.0</p>
      </div>
    </nav>
  );

  return (
    <TooltipProvider delayDuration={200}>
      <div className="flex min-h-screen bg-muted/30">
        {/* Desktop sidebar */}
        <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col border-r bg-background lg:flex">
          <div className="flex items-center gap-2.5 border-b px-4 py-4">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary text-primary-foreground">
              <Activity className="h-5 w-5" />
            </div>
            <div className="leading-tight">
              <p className="text-sm font-semibold">LLM Gateway</p>
              <p className="text-xs text-muted-foreground">Admin console</p>
            </div>
          </div>
          {navList}
        </aside>

        {/* Mobile sidebar sheet */}
        <Sheet open={sidebarOpen} onOpenChange={setSidebarOpen}>
          <SheetContent side="left" className="w-72 p-0 pb-safe">
            <SheetTitle className="flex items-center gap-2 border-b px-4 py-4 text-sm">
              <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary text-primary-foreground">
                <Activity className="h-4 w-4" />
              </div>
              LLM Gateway Console
            </SheetTitle>
            {navList}
          </SheetContent>
        </Sheet>

        <div className="flex min-w-0 flex-1 flex-col">
          {/* Topbar */}
          <header className="sticky top-0 z-20 border-b bg-background/80 pt-safe backdrop-blur supports-[backdrop-filter]:bg-background/60">
            <div className="flex items-center gap-2 px-3 py-2.5 sm:gap-3 sm:px-4 sm:py-3">
              <Button variant="outline" size="icon" className="lg:hidden" onClick={() => setSidebarOpen(true)} aria-label="Open navigation">
                <Menu className="h-4 w-4" />
              </Button>
              <div className="min-w-0">
                <h1 className="truncate text-sm font-semibold sm:text-base">{TITLES[view].title}</h1>
                <p className="hidden truncate text-xs text-muted-foreground sm:block">{TITLES[view].caption}</p>
              </div>

              <div className="ml-auto flex items-center gap-1.5 sm:gap-2">
                {overview.data ? (
                  <>
                    {/* Compact vitals on small screens: status pill only */}
                    <div className="md:hidden">
                      <StatusBadge state={health} />
                    </div>
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <div className="hidden items-center gap-2 rounded-md border px-2.5 py-1.5 text-xs md:flex">
                          <StatusBadge state={health} />
                          <Separator orientation="vertical" className="h-4" />
                          <span className="text-muted-foreground">
                            {overview.data.configVersion ?? "—"}
                          </span>
                          <Separator orientation="vertical" className="h-4" />
                          <span className="tabular-nums text-muted-foreground">
                            up {formatUptime(overview.data.uptimeSeconds)}
                          </span>
                        </div>
                      </TooltipTrigger>
                      <TooltipContent>Gateway vitals (refreshed every 4s)</TooltipContent>
                    </Tooltip>
                  </>
                ) : null}
                <Badge variant={isDemo ? "secondary" : "outline"} className="max-w-[104px] gap-1 sm:max-w-none">
                  <FlaskConical className="h-3 w-3 shrink-0" />
                  <span className="truncate">{isDemo ? "demo gateway" : session.base ?? "live gateway"}</span>
                </Badge>
                <Badge variant="outline" className="hidden gap-1.5 sm:flex">
                  <LiveDot /> polling
                </Badge>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <Button variant="outline" size="icon" onClick={() => setTheme(theme === "dark" ? "light" : "dark")} aria-label="Toggle theme">
                      <Sun className="h-4 w-4 dark:hidden" />
                      <Moon className="hidden h-4 w-4 dark:block" />
                    </Button>
                  </TooltipTrigger>
                  <TooltipContent>Toggle theme</TooltipContent>
                </Tooltip>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <Button variant="outline" size="icon" onClick={disconnect} aria-label="Disconnect">
                      <LogOut className="h-4 w-4" />
                    </Button>
                  </TooltipTrigger>
                  <TooltipContent>Disconnect</TooltipContent>
                </Tooltip>
              </div>
            </div>
          </header>

          <main className="mx-auto w-full max-w-[1400px] flex-1 px-3 py-4 sm:px-4 sm:py-5">{children}</main>

          <footer className="mt-auto border-t bg-background pb-safe">
            <div className="mx-auto flex w-full max-w-[1400px] flex-wrap items-center justify-between gap-2 px-3 py-3 text-xs text-muted-foreground sm:px-4">
              <span className="flex items-center gap-1.5">
                <Radio className="h-3 w-3" />
                {isDemo
                  ? "Demo mode — traffic, failovers and breakers are simulated in-process"
                  : "Live mode — read-only over the gateway operational API"}
              </span>
              <span className="hidden sm:inline">Prompts, completions and credentials are never recorded by the gateway</span>
            </div>
          </footer>
        </div>
      </div>
    </TooltipProvider>
  );
}

