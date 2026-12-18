import type { Room, RoomAgent, RoomRun } from "./api";

/** Living office scene: pure layout + bubble logic (no React), so every animation maps to real data. */
export const SCENE_W = 1200;
export const SCENE_H = 640;

export type Zone = "lounge" | "radar" | "desks" | "workshop" | "infirmary" | "closet";
export const ZONES: Record<Zone, { x: number; y: number; w: number; h: number }> = {
  lounge: { x: 16, y: 104, w: 360, h: 248 },
  radar: { x: 392, y: 104, w: 400, h: 248 },
  desks: { x: 808, y: 104, w: 376, h: 248 },
  infirmary: { x: 16, y: 368, w: 280, h: 152 },
  closet: { x: 16, y: 528, w: 280, h: 104 },
  workshop: { x: 312, y: 368, w: 568, h: 264 },
};
export const RADAR = { x: 592, y: 190 };
export const CLOUD = { x: 1040, y: 470 };
export const BELT_Y = 600;
/** Foot of the big character in the close-up. */
export const STAGE = { x: 300, y: 560 };

export function zoneOf(a: RoomAgent): Zone {
  if (a.state === "disabled") return "closet";
  if (a.state === "error") return "infirmary";
  if (a.state === "sleeping") return "lounge";
  if (a.state === "waiting" || a.activity === "scanning") return "radar";
  if (a.activity === "applying") return "workshop";
  return "desks";
}

export function deskSlot(i: number): { x: number; y: number } {
  return i < 8 ? { x: 846 + (i % 4) * 86, y: i < 4 ? 222 : 328 } : { x: 830 + (i - 8) * 30, y: 150 };
}

export function slot(zone: Zone, i: number): { x: number; y: number } {
  switch (zone) {
    case "lounge": return { x: 72 + (i % 4) * 84, y: 222 + Math.floor(i / 4) * 64 };
    case "radar": {
      const around = [[740, 335], [445, 335], [740, 232], [445, 232], [535, 345], [650, 345]];
      const [x, y] = around[i % around.length];
      return { x: x + Math.floor(i / around.length) * 22, y };
    }
    case "desks": return deskSlot(i);
    case "workshop": return { x: 352 + i * 52, y: 572 };
    case "infirmary": return { x: 64 + (i % 5) * 48, y: i < 5 ? 470 : 512 };
    case "closet": return { x: 44 + i * 26, y: 620 };
  }
}

export interface Placed { agent: RoomAgent; zone: Zone; index: number; x: number; y: number }

/** Stable slots: agents sorted by id inside each zone; agents sharing a scan stand next to each other. */
export function layout(agents: RoomAgent[]): Placed[] {
  const byZone = new Map<Zone, RoomAgent[]>();
  for (const a of agents) {
    const z = zoneOf(a);
    byZone.set(z, [...(byZone.get(z) ?? []), a]);
  }
  const out: Placed[] = [];
  for (const [zone, list] of byZone) {
    list.sort((a, b) => (zone === "radar" ? (a.run?.scan_run_id ?? "").localeCompare(b.run?.scan_run_id ?? "") : 0) || a.id.localeCompare(b.id));
    list.forEach((agent, index) => out.push({ agent, zone, index, ...slot(zone, index) }));
  }
  return out;
}

export const isBusy = (a: RoomAgent) => a.state === "working" || a.state === "waiting";

/** First active agent seen on each running scan = the one the others "join". */
export function scanOwners(agents: RoomAgent[]): Map<string, RoomAgent> {
  const owners = new Map<string, RoomAgent>();
  for (const a of agents) {
    const s = isBusy(a) ? a.run?.scan_run_id : null;
    if (s && !owners.has(s)) owners.set(s, a);
  }
  return owners;
}

export type BubbleKind = "say" | "think" | "error";
export interface BubbleSpec {
  agentId: string; key: string; vars: Record<string, string | number>; prio: number; kind: BubbleKind;
}

const lastMsg = (a: RoomAgent) => (a.steps_tail[a.steps_tail.length - 1]?.message ?? "").slice(0, 40);

function phaseBubble(a: RoomAgent, owners: Map<string, RoomAgent>): BubbleSpec | null {
  const r = a.run;
  const base = { agentId: a.id, prio: 2 };
  if (a.state === "waiting" || a.activity === "scanning") {
    const owner = r?.scan_run_id ? owners.get(r.scan_run_id) : undefined;
    return owner && owner.id !== a.id
      ? { ...base, key: "joinScan", vars: { owner: owner.name }, kind: "say" }
      : { ...base, key: "scanStart", vars: {}, kind: "say" };
  }
  if (a.activity === "thinking") {
    return { ...base, key: "thinking", vars: { total: r?.progress.propose?.total ?? r?.ai_job?.total ?? r?.findings ?? 0 }, kind: "think" };
  }
  if (a.activity === "applying") return { ...base, key: "applying", vars: { total: r?.progress.apply?.total ?? 0 }, kind: "say" };
  if (a.activity === "reporting") return { ...base, key: "reporting", vars: {}, kind: "say" };
  return null;
}

export interface SceneFx { applied: number; failed: number; superseded: string[] }

/** Bubbles and effects from what changed between two snapshots. Replaying the same snapshot yields nothing. */
export function diffSnapshots(prev: Map<string, RoomAgent> | null, room: Room): { bubbles: BubbleSpec[]; fx: SceneFx } {
  const owners = scanOwners(room.agents);
  const bubbles: BubbleSpec[] = [];
  const fx: SceneFx = { applied: 0, failed: 0, superseded: [] };
  for (const a of room.agents) {
    const p = prev?.get(a.id);
    const out: BubbleSpec[] = [];
    if (!prev) {
      const b = isBusy(a) ? phaseBubble(a, owners) : null;
      if (b) bubbles.push(b);
      continue;
    }
    if (!p) continue;
    if (a.state !== p.state || a.activity !== p.activity || a.run?.phase !== p.run?.phase) {
      if (a.state === "error") out.push({ agentId: a.id, key: "error", vars: { msg: lastMsg(a) }, prio: 5, kind: "error" });
      else if (isBusy(a)) {
        const b = phaseBubble(a, owners);
        if (b) out.push(b);
      }
    }
    const r = a.run;
    const q = p.run && r && p.run.id === r.id ? p.run : null;
    if (r && q) {
      const d = (f: (x: RoomRun) => number) => f(r) - f(q);
      const dn = d((x) => x.ai_job?.stages.neighbour ?? 0);
      if (dn >= 5) out.push({ agentId: a.id, key: "neighbour", vars: { n: dn }, prio: 3, kind: "think" });
      if (d((x) => x.ai_job?.proposals ?? 0) >= 5) out.push({ agentId: a.id, key: "aiProposals", vars: { n: r.ai_job?.proposals ?? 0 }, prio: 3, kind: "think" });
      const da = d((x) => x.progress.apply?.applied ?? 0);
      if (da > 0) { fx.applied += da; out.push({ agentId: a.id, key: "applied", vars: { n: r.progress.apply?.applied ?? 0 }, prio: 3, kind: "say" }); }
      const df = d((x) => x.progress.apply?.failed ?? 0);
      if (df > 0) { fx.failed += df; out.push({ agentId: a.id, key: "failed", vars: { n: r.progress.apply?.failed ?? 0 }, prio: 4, kind: "error" }); }
      if (d((x) => x.progress.apply?.held ?? 0) > 0) {
        const by = Object.entries(r.progress.apply?.held_by ?? {}).sort((x, y) => (y[1] ?? 0) - (x[1] ?? 0))[0]?.[0] ?? "other";
        out.push({ agentId: a.id, key: "held", vars: { n: r.progress.apply?.held ?? 0, by }, prio: 3, kind: "say" });
      }
      const note = (k: string) => (x: RoomRun) => x.ai_job?.notes.filter((n) => n.kind === k).length ?? 0;
      if (d(note("superseded")) > 0) {
        fx.superseded.push(a.id);
        const n = r.ai_job?.notes.filter((x) => x.kind === "superseded").reduce((s, x) => s + (x.count ?? 0), 0) ?? 0;
        out.push({ agentId: a.id, key: "superseded", vars: { n }, prio: 3, kind: "say" });
      }
      if (d(note("budget")) > 0) out.push({ agentId: a.id, key: "budget", vars: {}, prio: 4, kind: "say" });
      if (d(note("ai_off")) > 0) out.push({ agentId: a.id, key: "aiOff", vars: {}, prio: 4, kind: "say" });
      if (q.status === "running" && r.status !== "running") {
        out.push({ agentId: a.id, key: "done", vars: { f: r.findings, p: r.proposals_created, a: r.auto_applied }, prio: 4, kind: "say" });
      }
    }
    if (out.length) bubbles.push(out.reduce((best, b) => (b.prio > best.prio ? b : best)));
  }
  return { bubbles, fx };
}

/** Tags applied today (local day): finished runs + the live counter of the running one. */
export function appliedToday(agents: RoomAgent[], now: number): number {
  const day = new Date(now).toDateString();
  let n = 0;
  for (const a of agents) {
    for (const h of a.history) {
      if (new Date(h.started_at).toDateString() !== day) continue;
      n += a.run?.id === h.id && a.run.status === "running" ? a.run.progress.apply?.applied ?? 0 : h.auto_applied;
    }
  }
  return n;
}

export function bubbleTtl(text: string): number {
  return Math.min(8000, Math.max(4000, 3500 + 45 * text.length));
}

/** Deterministic 0..1 from an id, to desynchronise blinks and bobs between characters. */
export function hash01(id: string): number {
  let h = 0;
  for (let i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) >>> 0;
  return (h % 1000) / 1000;
}
