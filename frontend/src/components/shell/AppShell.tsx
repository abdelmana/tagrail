import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Languages, LogOut, Menu, Moon, Search, Sparkles, Sun, X } from "lucide-react";
import { Suspense, useEffect, useRef, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useI18n } from "../../i18n";
import { api, ApiError } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { useTheme } from "../../lib/theme";
import { errMsg, useToast } from "../../lib/toast-context";
import { useAi } from "../../lib/ai-context";
import { AiProvider } from "../ai/AiProvider";
import { ScanCenter } from "../scan/ScanCenter";
import { ScanPill } from "../scan/ScanPill";
import { useScanCenter } from "../scan/useScanCenter";
import { Button, IconButton } from "../ui/Button";
import { PageSkeleton } from "../ui/States";
import { TopProgress } from "../ui/TopProgress";
import { CommandPalette } from "./CommandPalette";
import { AgentDock } from "./AgentDock";
import { CopilotPanel } from "./CopilotPanel";
import { Logo } from "./Logo";
import { NAV } from "./nav";

function initials(name: string): string {
  return name.split(/[\s@._-]+/).filter(Boolean).slice(0, 2).map((p) => p[0]?.toUpperCase()).join("");
}

export function AppShell() {
  return (
    <AiProvider>
      <Shell />
    </AiProvider>
  );
}

function Shell() {
  const { t, locale, setLocale } = useI18n();
  const { user, can, logout } = useAuth();
  const [theme, toggleTheme] = useTheme();
  const toast = useToast();
  const qc = useQueryClient();
  const location = useLocation();
  const navigate = useNavigate();
  const { copilotOpen, setCopilotOpen } = useAi();
  const [navOpen, setNavOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [lastPath, setLastPath] = useState(location.pathname);

  if (lastPath !== location.pathname) {
    setLastPath(location.pathname);
    setNavOpen(false);
  }

  const stats = useQuery({ queryKey: ["remediation-stats"], queryFn: () => api.remediation.stats(), enabled: can("remediation:read"), refetchInterval: 20_000, meta: { silent: true } });
  const scanCenter = useScanCenter();
  const active = useQuery({
    queryKey: ["scans", "active"],
    queryFn: () => api.scans.active(),
    enabled: can("inventory:read"),
    meta: { silent: true },
    refetchInterval: (q) => (q.state.data?.running ? 3000 : 30_000),
  });
  const running = active.data?.running ?? null;

  // Completion toast, once per scan (also across reloads of the same tab).
  const prevRunningId = useRef<string | null>(null);
  const centerOn = scanCenter.current;
  const openCenter = scanCenter.open;
  useEffect(() => {
    const prev = prevRunningId.current;
    prevRunningId.current = running?.id ?? null;
    const last = active.data?.last;
    if (!prev || running || !last || last.id !== prev) return;
    qc.invalidateQueries();
    const key = `tw-scan-toast-${last.id}`;
    if (sessionStorage.getItem(key) || centerOn === last.id) return;
    sessionStorage.setItem(key, "1");
    const msg = last.status === "success" ? t("scanCenter.toastDone", { s: last.score })
      : last.status === "partial" ? t("scanCenter.toastPartial", { n: last.errors }) : t("scanCenter.toastFailed");
    toast.push(msg, last.status === "success" ? "ok" : last.status === "partial" ? "info" : "bad",
      { label: t("scanCenter.toastAction"), onClick: () => openCenter(last.id) });
  }, [running, active.data, qc, toast, t, centerOn, openCenter]);

  const scan = useMutation({
    mutationFn: () => api.scans.start(),
    onSuccess: (s) => {
      qc.invalidateQueries({ queryKey: ["scans"] });
      scanCenter.open(s.id);
    },
    onError: async (e) => {
      if (e instanceof ApiError && e.status === 409) {
        const r = (await active.refetch()).data?.running;
        if (r) return scanCenter.open(r.id);
      }
      toast.push(errMsg(e), "bad");
    },
  });

  useEffect(() => {
    let gAt = 0;
    const h = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((o) => !o);
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "j" && can("assistant:use")) {
        e.preventDefault();
        setCopilotOpen((o) => !o);
      }
      const el = e.target as HTMLElement | null;
      if (e.ctrlKey || e.metaKey || e.altKey || el?.closest("input, textarea, select, [contenteditable='true']")) return;
      if (e.key === "g") gAt = e.timeStamp;
      else if (e.key === "a" && e.timeStamp - gAt < 1000 && can("agents:read")) {
        gAt = 0;
        navigate("/app/agents/room");
      }
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [can, setCopilotOpen, navigate]);

  const pending = stats.data?.by_status?.pending ?? 0;

  const sidebar = (
    <nav className="flex h-full flex-col">
      <div className="flex h-16 items-center px-5">
        <NavLink to="/app">
          <Logo />
        </NavLink>
      </div>
      <div className="flex-1 space-y-6 overflow-y-auto px-3 py-4">
        {NAV.map((s) => {
          const items = s.items.filter((i) => can(i.permission));
          if (!items.length) return null;
          return (
            <div key={s.section}>
              <div className="label mb-2 px-3">{t(s.section)}</div>
              <ul className="space-y-0.5">
                {items.map((i) => (
                  <li key={i.to}>
                    <NavLink
                      to={i.to}
                      end={i.to === "/app" || i.to === "/app/agents"}
                      className={({ isActive }) =>
                        cn(
                          "group relative flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition",
                          isActive ? "bg-gradient-to-r from-accent/15 to-transparent text-fg" : "text-fg-2 hover:bg-panel-2 hover:text-fg",
                        )
                      }
                    >
                      {({ isActive }) => (
                        <>
                          {isActive && <span className="absolute inset-y-1.5 left-0 w-0.5 rounded-full bg-accent shadow-glow" />}
                          <i.icon className={cn("h-4 w-4", isActive ? "text-accent" : "text-fg-3 group-hover:text-fg-2")} />
                          <span className="flex-1">{t(i.label)}</span>
                          {i.badge === "pending" && pending > 0 && (
                            <span className="rounded-full bg-warn/15 px-1.5 text-2xs font-semibold text-warn" title={t("shell.pendingBadge", { n: pending })}>{pending}</span>
                          )}
                        </>
                      )}
                    </NavLink>
                  </li>
                ))}
              </ul>
            </div>
          );
        })}
      </div>
      {user && (
        <div className="border-t border-line p-3">
          <div className="flex items-center gap-3 rounded-xl p-2">
            <div className="flex h-9 w-9 items-center justify-center rounded-full bg-gradient-to-br from-[rgb(var(--accent))] to-[rgb(var(--accent-2))] text-xs font-bold text-white">
              {initials(user.full_name || user.email)}
            </div>
            <div className="min-w-0 flex-1">
              <div className="truncate text-sm font-medium">{user.full_name || user.username}</div>
              <div className="truncate text-2xs text-fg-3">{user.roles.map((r) => r.label || r.name).join(", ") || user.email}</div>
            </div>
            <IconButton onClick={() => void logout()} aria-label={t("shell.logout")} title={t("shell.logout")} icon={<LogOut className="h-4 w-4" />} />
          </div>
        </div>
      )}
    </nav>
  );

  return (
    <div className="relative min-h-screen">
      <TopProgress />
      <div className="aurora pointer-events-none fixed inset-0" />
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-64 border-r border-line bg-panel/60 backdrop-blur-xl lg:block">{sidebar}</aside>
      {navOpen && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-black/60" onClick={() => setNavOpen(false)} />
          <aside className="relative h-full w-72 border-r border-line bg-panel animate-fade-up">{sidebar}</aside>
        </div>
      )}

      <div className="relative lg:pl-64">
        <header className="sticky top-0 z-20 flex h-16 items-center gap-3 border-b border-line bg-bg/70 px-4 backdrop-blur-xl lg:px-8">
          <IconButton className="lg:hidden" onClick={() => setNavOpen(true)} icon={<Menu className="h-5 w-5" />} aria-label="menu" />
          <button
            type="button"
            onClick={() => setPaletteOpen(true)}
            className="flex h-9 w-full max-w-md items-center gap-2 rounded-lg border border-line bg-panel-2/60 px-3 text-sm text-fg-3 transition hover:border-accent/40"
          >
            <Search className="h-4 w-4" />
            <span className="flex-1 truncate text-left">{t("shell.search")}</span>
            <span className="kbd hidden sm:inline">Ctrl K</span>
          </button>
          <div className="ml-auto flex items-center gap-1.5">
            {can("agents:read") && <AgentDock />}
            <ScanPill running={running} canScan={can("inventory:scan")} starting={scan.isPending} onOpen={scanCenter.open} onStart={() => scan.mutate()} />
            {can("assistant:use") && (
              <Button size="sm" variant={copilotOpen ? "ai" : "aiSoft"} icon={<Sparkles className="h-4 w-4" />} onClick={() => setCopilotOpen((o) => !o)}
                title={`${t("shell.copilot")} (Ctrl J)`} aria-pressed={copilotOpen}>
                <span className="hidden md:inline">{t("shell.copilot")}</span>
              </Button>
            )}
            <IconButton onClick={() => setLocale(locale === "fr" ? "en" : "fr")} title={t("shell.language")} icon={<Languages className="h-4 w-4" />} aria-label={t("shell.language")} />
            <IconButton onClick={toggleTheme} title={t("shell.theme")} aria-label={t("shell.theme")} icon={theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />} />
          </div>
        </header>

        <main className={cn("relative mx-auto max-w-[1600px] px-4 py-6 transition-[padding] lg:px-8", copilotOpen && "xl:pr-[440px]")}>
          <Suspense fallback={<PageSkeleton />}>
            <Outlet />
          </Suspense>
        </main>
      </div>

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} onScan={() => scan.mutate()} onCopilot={() => setCopilotOpen(true)} />
      {scanCenter.current && can("inventory:read") && (
        <ScanCenter id={scanCenter.current} onClose={scanCenter.close} onOpen={scanCenter.open} />
      )}
      {copilotOpen && (
        <aside className="fixed inset-y-0 right-0 z-30 flex w-full max-w-[420px] flex-col border-l border-line bg-panel/95 backdrop-blur-xl animate-slide-in">
          <div className="flex h-16 items-center justify-between border-b border-line px-4">
            <div className="flex items-center gap-2 font-display font-semibold">
              <Sparkles className="h-4 w-4 text-accent-2" /> {t("copilot.title")}
            </div>
            <IconButton onClick={() => setCopilotOpen(false)} icon={<X className="h-4 w-4" />} aria-label="close" />
          </div>
          <CopilotPanel />
        </aside>
      )}
    </div>
  );
}
