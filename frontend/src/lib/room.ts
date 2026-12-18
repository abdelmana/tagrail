import { useQuery } from "@tanstack/react-query";
import { useEffect, useState, useSyncExternalStore } from "react";
import { api, type Room, type RoomAgent, type RoomRun } from "./api";
import { useAuth } from "./auth-context";

const ACTIVE = new Set(["working", "waiting"]);

/** One shared poll for the agents room and the shell dock: fast while an agent works, slow otherwise. */
export function useRoom() {
  const { can } = useAuth();
  return useQuery({
    queryKey: ["agents-room"],
    queryFn: api.agents.room,
    enabled: can("agents:read"),
    meta: { silent: true },
    refetchInterval: (q) => (q.state.data?.agents.some((a) => ACTIVE.has(a.state)) ? 2500 : 15_000),
  });
}

export const isActive = (a: RoomAgent) => ACTIVE.has(a.state);

const motionQuery = typeof window !== "undefined" ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;

export function useReducedMotion(): boolean {
  return useSyncExternalStore(
    (cb) => { motionQuery?.addEventListener("change", cb); return () => motionQuery?.removeEventListener("change", cb); },
    () => motionQuery?.matches ?? false,
    () => false,
  );
}

/** Current time, ticking every second (every minute under reduced motion). */
export function useNow(): number {
  const reduced = useReducedMotion();
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), reduced ? 60_000 : 1000);
    return () => window.clearInterval(id);
  }, [reduced]);
  return now;
}

/** Offset to add to the local clock to match the server's (countdowns stay exact on skewed machines). */
export function clockSkew(room: Room | undefined, fetchedAt: number): number {
  return room ? new Date(room.server_time).getTime() - fetchedAt : 0;
}

export function fmtCountdown(ms: number, locale: "fr" | "en"): string {
  const s = Math.max(0, Math.round(ms / 1000));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  const pad = (n: number) => String(n).padStart(2, "0");
  if (d) return `${d} ${locale === "fr" ? "j" : "d"} ${h} h`;
  if (h) return `${h} h ${pad(m)}`;
  return `${m} min ${pad(s % 60)} s`;
}

export function initials(name: string): string {
  return name.split(/[\s_-]+/).filter(Boolean).slice(0, 2).map((p) => p[0]?.toUpperCase()).join("") || "?";
}

/** Progress of the current activity, null when indeterminate. */
export function workProgress(a: RoomAgent): { value: number; max: number } | null {
  const p = rawProgress(a);
  return p ? { value: Math.min(p.value, p.max), max: p.max } : null;
}

function rawProgress(a: RoomAgent): { value: number; max: number } | null {
  const r = a.run;
  if (!r || r.status !== "running") return null;
  if (a.activity === "scanning") return r.scan?.percent != null ? { value: r.scan.percent, max: 100 } : null;
  if (a.activity === "thinking") return r.ai_job ? { value: r.ai_job.processed, max: Math.max(1, r.ai_job.total) } : null;
  if (a.activity === "applying") {
    const ap = r.progress.apply;
    return ap?.total ? { value: ap.done ?? 0, max: ap.total } : null;
  }
  return null;
}

export function runTokens(r: RoomRun | null): number {
  return r?.ai_job ? r.ai_job.tokens_in + r.ai_job.tokens_out : 0;
}

export type GraphNodeId = "resources" | "rules" | "skills" | "neighbours" | "ai" | "none" | "proposals" | "applied" | "held" | "failed" | "pending";
export interface GraphData {
  nodes: Record<GraphNodeId, number>;
  sources: GraphNodeId[];
  outcomes: GraphNodeId[];
  observeOnly: boolean;
  active: "think" | "apply" | null;
  confidence: { high: number; medium: number; low: number };
  heldBy: Record<string, number>;
}

/** Reasoning flow of a run: resources → answering stage → proposals → outcome. Pure, for the SVG graph. */
export function buildGraph(run: RoomRun): GraphData {
  const st = run.ai_job?.stages ?? {};
  const ap = run.progress.apply ?? {};
  const mode = run.params.mode ?? "propose";
  const proposals = run.ai_job?.proposals ?? run.proposals_created;
  const applied = ap.applied ?? run.auto_applied;
  const failed = ap.failed ?? run.failed;
  const held = ap.held ?? 0;
  const running = run.status === "running";
  return {
    nodes: {
      resources: run.ai_job?.processed ?? run.findings,
      rules: st.rule ?? 0, skills: st.skill ?? 0, neighbours: st.neighbour ?? 0, ai: (st.ai ?? 0) + (st.hybrid ?? 0), none: st.none ?? 0,
      proposals, applied, held, failed, pending: Math.max(0, proposals - applied - failed - held),
    },
    sources: ["rules", "skills", "neighbours", "ai", "none"],
    outcomes: mode === "autopilot" ? ["applied", "held", "failed", "pending"] : ["pending"],
    observeOnly: mode === "observe",
    active: !running ? null : run.phase === "apply" ? "apply" : run.phase === "analyse" || run.phase === "propose" ? "think" : null,
    confidence: { high: run.ai_job?.confidence.high ?? 0, medium: run.ai_job?.confidence.medium ?? 0, low: run.ai_job?.confidence.low ?? 0 },
    heldBy: (ap.held_by ?? {}) as Record<string, number>,
  };
}
