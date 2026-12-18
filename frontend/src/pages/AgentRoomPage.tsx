import { Bot, Orbit, Plus, Settings2, Sparkles, WifiOff } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Badge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { Segmented } from "../components/ui/Field";
import { PageHeader } from "../components/ui/Layout";
import { EmptyState, ErrorState, ProgressBar, Skeleton } from "../components/ui/States";
import { useI18n } from "../i18n";
import type { RoomAgent, RoomState } from "../lib/api";
import { cn } from "../lib/cn";
import { fmtCompact } from "../lib/format";
import { clockSkew, isActive, useNow, useReducedMotion, useRoom } from "../lib/room";
import { ActivityWall } from "./agents/room/ActivityWall";
import { AgentPod } from "./agents/room/AgentPod";
import { AgentRoomDrawer, type RoomTab } from "./agents/room/AgentRoomDrawer";
import { RoomScene } from "./agents/room/scene/RoomScene";
import { RunTracker } from "./agents/RunTracker";

type Filter = "all" | "working" | "sleeping" | "error" | "disabled";
type View = "scene" | "list";
const VIEW_KEY = "tw-room-view";
const MATCH: Record<Filter, (s: RoomState) => boolean> = {
  all: () => true, working: (s) => s === "working" || s === "waiting", sleeping: (s) => s === "sleeping",
  error: (s) => s === "error", disabled: (s) => s === "disabled",
};

function Kpi({ value, label, tone }: { value: number; label: string; tone: string }) {
  return (
    <div className="flex items-baseline gap-1.5 rounded-xl border border-line bg-panel/60 px-3 py-2 backdrop-blur">
      <span className={cn("font-display text-xl font-semibold tabular-nums", tone)}>{value}</span>
      <span className="text-xs text-fg-3">{label}</span>
    </div>
  );
}

/** Agents sharing a running scan sit together in a dashed frame. */
function groupFloor(agents: RoomAgent[]): RoomAgent[][] {
  const groups = new Map<string, RoomAgent[]>();
  const out: RoomAgent[][] = [];
  for (const a of agents) {
    const scan = isActive(a) ? a.run?.scan_run_id : null;
    if (!scan) { out.push([a]); continue; }
    const g = groups.get(scan);
    if (g) g.push(a);
    else { const ng = [a]; groups.set(scan, ng); out.push(ng); }
  }
  return out;
}

export default function AgentRoomPage() {
  const { t, locale } = useI18n();
  const room = useRoom();
  const localNow = useNow();
  const now = localNow + clockSkew(room.data, room.dataUpdatedAt);
  const [filter, setFilter] = useState<Filter>("all");
  const reduced = useReducedMotion();
  const [view, setViewState] = useState<View>(() => (localStorage.getItem(VIEW_KEY) === "list" ? "list" : "scene"));
  const setView = (v: View) => { setViewState(v); localStorage.setItem(VIEW_KEY, v); };
  const [params, setParams] = useSearchParams();
  const [tracking, setTracking] = useState<{ runId: string; name: string } | null>(null);
  const selectedId = params.get("agent");
  const tab = (params.get("tab") as RoomTab) || "live";
  const open = (id: string | null, nextTab: RoomTab = "live") => setParams((p) => {
    const n = new URLSearchParams(p);
    if (id) { n.set("agent", id); n.set("tab", nextTab); } else { n.delete("agent"); n.delete("tab"); }
    return n;
  }, { replace: true });

  const agents = room.data?.agents ?? [];
  const order = new Map(agents.map((a, i) => [a.id, i]));
  const selected = agents.find((a) => a.id === selectedId) ?? null;
  const count = (f: Filter) => agents.filter((a) => MATCH[f](a.state)).length;
  const ai = room.data?.ai;
  const shown = agents.filter((a) => MATCH[filter](a.state));
  const anyActive = agents.some(isActive);
  const floor = (
    <div className="relative min-h-[420px] overflow-hidden rounded-2xl border border-line bg-panel/30 p-5">
      <svg className="pointer-events-none absolute inset-0 h-full w-full text-line opacity-40" aria-hidden>
        <defs>
          <pattern id="room-floor" width="32" height="32" patternUnits="userSpaceOnUse">
            <path d="M32 0H0V32" fill="none" stroke="currentColor" strokeWidth="0.6" />
          </pattern>
        </defs>
        <rect width="100%" height="100%" fill="url(#room-floor)" />
      </svg>
      <div className="relative flex flex-wrap content-start gap-4">
        {groupFloor(shown).map((g) => g.length > 1 ? (
          <div key={g[0].id} className="relative flex flex-wrap gap-3 rounded-2xl border border-dashed border-accent/40 bg-accent/5 p-3 pt-7" title={t("room.sharedScanHint")}>
            <span className="absolute left-3 top-1.5 text-2xs font-medium text-accent">
              {t("room.sharedScan")}{g[0].run?.scan?.percent != null ? ` · ${Math.floor(g[0].run.scan.percent)} %` : ""}
            </span>
            {g.map((a) => <AgentPod key={a.id} agent={a} now={now} onOpen={() => open(a.id)} />)}
          </div>
        ) : <AgentPod key={g[0].id} agent={g[0]} now={now} onOpen={() => open(g[0].id)} />)}
      </div>
    </div>
  );

  return (
    <div>
      <PageHeader icon={<Orbit />} title={t("room.title")} subtitle={t("room.subtitle")}
        actions={<>
          <Badge tone={anyActive ? "accent" : "neutral"} dot>{t("room.live")}</Badge>
          <Link to="/app/agents"><Button size="sm" variant="secondary" icon={<Settings2 className="h-4 w-4" />}>{t("room.configure")}</Button></Link>
        </>}
      />

      {room.isError && room.data && (
        <div className="mb-4 flex items-center gap-2 rounded-xl border border-warn/30 bg-warn/10 px-4 py-2 text-xs text-warn"><WifiOff className="h-4 w-4" />{t("room.lostConnection")}</div>
      )}
      {room.isError && !room.data ? <ErrorState error={room.error} onRetry={() => room.refetch()} retryLabel={t("common.retry")} /> : room.isPending ? (
        <div className="flex flex-wrap gap-4">{Array.from({ length: 8 }, (_, i) => <Skeleton key={i} className="h-44 w-60 rounded-2xl" />)}</div>
      ) : !agents.length ? (
        <Card><EmptyState icon={<Bot />} title={t("room.empty.title")} description={t("room.empty.body")}
          action={<Link to="/app/agents"><Button variant="primary" icon={<Plus className="h-4 w-4" />}>{t("room.empty.cta")}</Button></Link>} /></Card>
      ) : (
        <>
          <div className="mb-4 flex flex-wrap items-center gap-2">
            <Kpi value={count("working")} label={t("room.kpi.working")} tone="text-accent" />
            <Kpi value={count("sleeping")} label={t("room.kpi.sleeping")} tone="text-fg-2" />
            <Kpi value={count("error")} label={t("room.kpi.error")} tone={count("error") ? "text-bad" : "text-fg-3"} />
            {ai && (
              <div className="min-w-[220px] rounded-xl border border-line bg-panel/60 px-3 py-2 backdrop-blur">
                <div className="flex items-center justify-between gap-3 text-xs">
                  <span className="flex items-center gap-1.5 text-fg-3"><Sparkles className="h-3.5 w-3.5 text-accent-2" />{ai.enabled ? t("room.kpi.budget") : t("room.kpi.aiOff")}</span>
                  {ai.enabled && <span className="font-mono text-fg-2">{fmtCompact(ai.used, locale)} / {fmtCompact(ai.budget, locale)}</span>}
                </div>
                {ai.enabled && <ProgressBar className="mt-1.5" value={ai.used} max={Math.max(1, ai.budget)} />}
              </div>
            )}
            <div className="ml-auto flex flex-wrap items-center gap-2">
              {view === "list" && (
                <Segmented size="sm" value={filter} onChange={setFilter}
                  options={(["all", "working", "sleeping", "error", "disabled"] as const).map((f) => ({ value: f, label: `${t(`room.filter.${f}`)} · ${count(f)}` }))} />
              )}
              <Segmented size="sm" value={view} onChange={setView}
                options={[{ value: "scene" as const, label: t("room.view.scene") }, { value: "list" as const, label: t("room.view.list") }]} />
            </div>
          </div>

          {view === "scene" ? (
            <>
              <div className="hidden lg:block">
                <RoomScene room={room.data} updatedAt={room.dataUpdatedAt} now={localNow} reduced={reduced} onOpen={(id) => open(id)} />
                <p className="mt-2 text-center text-2xs text-fg-3">{t("room.hint")}</p>
              </div>
              <div className="lg:hidden">{floor}</div>
              <ActivityWall className="mt-4 max-h-[320px]" feed={room.data.feed} colorOf={(id) => order.get(id) ?? 0} onPick={(id) => open(id, "reasoning")} />
            </>
          ) : (
            <div className="grid items-start gap-4 lg:grid-cols-[1fr_340px]">
              {floor}
              <ActivityWall feed={room.data.feed} colorOf={(id) => order.get(id) ?? 0} onPick={(id) => open(id, "reasoning")} />
            </div>
          )}
        </>
      )}

      {selected && (
        <AgentRoomDrawer agent={selected} tab={tab} now={now} onTab={(v) => open(selected.id, v)} onClose={() => open(null)}
          onTrack={(runId) => setTracking({ runId, name: selected.name })} />
      )}
      {tracking && <RunTracker runId={tracking.runId} agentName={tracking.name} onClose={() => setTracking(null)} />}
    </div>
  );
}
