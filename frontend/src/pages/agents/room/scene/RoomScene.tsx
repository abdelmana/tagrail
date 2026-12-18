import { useEffect, useRef, useState, type CSSProperties } from "react";
import { Badge } from "../../../../components/ui/Badge";
import { useI18n, type TKey } from "../../../../i18n";
import type { Room, RoomAgent } from "../../../../lib/api";
import { cn } from "../../../../lib/cn";
import { fmtCompact, fmtNumber } from "../../../../lib/format";
import { workProgress } from "../../../../lib/room";
import {
  appliedToday, BELT_Y, bubbleTtl, CLOUD, deskSlot, diffSnapshots, hash01, isBusy, layout, RADAR, SCENE_H, SCENE_W, STAGE,
  ZONES, type BubbleSpec, type Zone,
} from "../../../../lib/roomScene";
import { MODE_META } from "../../meta";
import { StateLine } from "../AgentPod";
import { Bubble } from "./Bubble";
import { Character } from "./Character";
import { ComicStage } from "./ComicStage";

const box: CSSProperties = { transformBox: "fill-box", transformOrigin: "center" };
const FX_MS = 3000;

interface Shown { spec: BubbleSpec; text: string; born: number; ttl: number }
interface Pos { x: number; y: number; zone: Zone; movedAt: number; flip: boolean }
/** Per-agent moments derived from real changes: fired, rehired, tags applied, failures. */
interface Life { fired?: number; rehired?: number; picked?: number; scratched?: number }
interface Track {
  room: Room | null; prev: Map<string, RoomAgent> | null;
  bubbles: Record<string, Shown>; pos: Record<string, Pos>; life: Record<string, Life>;
  applied: { at: number; n: number } | null; failed: { at: number; n: number } | null; superseded: { id: string; at: number }[];
}
const EMPTY: Track = { room: null, prev: null, bubbles: {}, pos: {}, life: {}, applied: null, failed: null, superseded: [] };
const FIRE_MS = 2600;
type StagePhase = "wake" | "spin" | "open" | "closing";

function ZoneBox({ id, label, dim }: { id: Zone | "aws"; label: string; dim?: boolean }) {
  const z = id === "aws" ? { x: 896, y: 368, w: 288, h: 264 } : ZONES[id];
  return (
    <g>
      <rect x={z.x} y={z.y} width={z.w} height={z.h} rx={18} fill={dim ? "rgb(var(--bg) / 0.6)" : "rgb(var(--panel) / 0.45)"}
        stroke="rgb(var(--line))" strokeWidth={1} />
      <text x={z.x + 14} y={z.y + 22} className="fill-fg-3 text-[11px] font-semibold uppercase tracking-[0.12em]">{label}</text>
    </g>
  );
}

function Clock({ now }: { now: number }) {
  const d = new Date(now);
  const m = d.getMinutes(), h = (d.getHours() % 12) + m / 60;
  const hand = (deg: number, len: number, w: number) => (
    <line x1={0} y1={0} x2={len * Math.sin((deg * Math.PI) / 180)} y2={-len * Math.cos((deg * Math.PI) / 180)} stroke="rgb(var(--fg))" strokeWidth={w} strokeLinecap="round" />
  );
  return (
    <g transform="translate(1146,48)">
      <circle r={32} fill="rgb(var(--panel))" stroke="rgb(var(--line-strong))" strokeWidth={2} />
      {Array.from({ length: 12 }, (_, i) => (
        <line key={i} x1={0} y1={-27} x2={0} y2={-23} stroke="rgb(var(--fg-3))" strokeWidth={1.5} transform={`rotate(${i * 30})`} />
      ))}
      {hand(h * 30, 15, 3)}{hand(m * 6, 23, 2)}
      <circle r={2.5} fill="rgb(var(--accent))" />
    </g>
  );
}

/** The living office: zones bound to real states, characters walking between them, bubbles from real deltas. */
export function RoomScene({ room, updatedAt, now, reduced, onOpen }: {
  room: Room; updatedAt: number; now: number; reduced: boolean; onOpen: (id: string) => void;
}) {
  const { t, locale } = useI18n();
  const [hover, setHover] = useState<string | null>(null);
  const [track, setTrack] = useState<Track>(EMPTY);
  const [hops, setHops] = useState<Record<string, number>>({});
  const [stage, setStage] = useState<{ id: string; phase: StagePhase } | null>(null);
  const timers = useRef<number[]>([]);
  const later = (ms: number, fn: () => void) => { timers.current.push(window.setTimeout(fn, ms)); };
  const clearTimers = () => { timers.current.forEach(window.clearTimeout); timers.current = []; };
  useEffect(() => () => timers.current.forEach(window.clearTimeout), []);
  const placed = layout(room.agents);
  // Click: a sleeping agent wakes up (eyes pop, "!"), spins awake, then steps into the close-up to introduce itself.
  const greet = (id: string) => {
    if (stage?.id === id) return;
    clearTimers();
    setHover(null);
    if (reduced) return setStage({ id, phase: "open" });
    const asleep = room.agents.find((a) => a.id === id)?.state === "sleeping";
    const spin = () => { setHops((h) => ({ ...h, [id]: (h[id] ?? 0) + 1 })); setStage({ id, phase: "spin" }); later(650, () => setStage({ id, phase: "open" })); };
    if (asleep) { setStage({ id, phase: "wake" }); later(700, spin); } else spin();
  };
  const closeStage = () => { clearTimers(); setStage(null); };
  const sleepStage = () => {
    if (!stage) return;
    clearTimers();
    if (reduced) return setStage(null);
    setStage({ id: stage.id, phase: "closing" });
    later(1100, () => setStage(null));
  };

  // Snapshot changed: derive bubbles, moves and effects once (state adjusted during render, React-approved pattern).
  if (track.room !== room) {
    const { bubbles, fx } = diffSnapshots(track.prev, room);
    const nb: Record<string, Shown> = {};
    for (const [id, b] of Object.entries(track.bubbles)) if (room.agents.some((a) => a.id === id) && b.born + b.ttl > updatedAt) nb[id] = b;
    bubbles.forEach((b, i) => {
      const cur = nb[b.agentId];
      if (cur && cur.spec.prio > b.prio) return;
      const vars = b.key === "held" ? { ...b.vars, by: t(`room.graph.heldBy.${b.vars.by}` as TKey) } : b.vars;
      const text = t(`room.bubble.${b.key}` as TKey, vars);
      nb[b.agentId] = { spec: b, text, born: updatedAt + (track.prev ? 0 : 400 * i), ttl: bubbleTtl(text) };
    });
    const pos: Record<string, Pos> = {};
    for (const p of placed) {
      const old = track.pos[p.agent.id];
      const moved = !old || old.x !== p.x || old.y !== p.y;
      pos[p.agent.id] = moved
        ? { x: p.x, y: p.y, zone: p.zone, movedAt: old ? updatedAt : 0, flip: old ? p.x < old.x : false }
        : old;
    }
    const life: Record<string, Life> = {};
    for (const a of room.agents) {
      const before = track.prev?.get(a.id);
      const l: Life = { ...track.life[a.id] };
      if (before && before.enabled && !a.enabled) l.fired = updatedAt;
      if (before && !before.enabled && a.enabled) l.rehired = updatedAt;
      const same = before?.run && a.run && before.run.id === a.run.id;
      if (same && (a.run?.progress.apply?.applied ?? 0) > (before?.run?.progress.apply?.applied ?? 0)) l.picked = updatedAt;
      if (same && (a.run?.progress.apply?.failed ?? 0) > (before?.run?.progress.apply?.failed ?? 0)) l.scratched = updatedAt;
      life[a.id] = l;
    }
    setTrack({
      room, prev: new Map(room.agents.map((a) => [a.id, a])), bubbles: nb, pos, life,
      applied: fx.applied ? { at: updatedAt, n: fx.applied } : track.applied,
      failed: fx.failed ? { at: updatedAt, n: fx.failed } : track.failed,
      superseded: [...track.superseded.filter((s) => updatedAt - s.at < FX_MS), ...fx.superseded.map((id) => ({ id, at: updatedAt }))],
    });
  }

  const agents = room.agents;
  const byId = new Map(agents.map((a) => [a.id, a]));
  const anyBusy = agents.some(isBusy);
  const scanning = agents.filter((a) => isBusy(a) && (a.activity === "scanning" || a.state === "waiting"));
  const minPct = scanning.length ? Math.min(...scanning.map((a) => a.run?.scan?.percent ?? 0)) : null;
  const hour = new Date(now).getHours();
  const day = hour >= 7 && hour < 19;
  const recent = (e: { at: number } | null) => !!e && now - e.at < FX_MS;
  const beltOn = recent(track.applied);
  const sparks = recent(track.failed);
  const nextWake = agents.map((a) => a.next_run_at).filter(Boolean).sort()[0] ?? null;
  const working = agents.filter(isBusy).length;
  const budgetPct = room.ai.budget ? Math.min(1, room.ai.used / room.ai.budget) : 0;
  const deskOf = new Map(placed.filter((p) => p.zone === "desks").map((p) => [p.agent.id, p.index]));
  const shared = new Map<string, RoomAgent[]>();
  for (const a of agents) if (isBusy(a) && a.run?.scan_run_id) shared.set(a.run.scan_run_id, [...(shared.get(a.run.scan_run_id) ?? []), a]);
  const visible = Object.entries(track.bubbles).filter(([, b]) => now >= b.born && now < b.born + b.ttl);
  const hovered = hover ? byId.get(hover) : undefined;
  const hp = hover ? track.pos[hover] : undefined;
  const staged = stage && (stage.phase === "open" || stage.phase === "closing") ? byId.get(stage.id) : undefined;
  const from = stage ? track.pos[stage.id] : undefined;

  return (
    <div className="relative">
      <svg viewBox={`0 0 ${SCENE_W} ${SCENE_H}`} role="img" aria-label={t("room.a11y.scene")} preserveAspectRatio="xMidYMid meet"
        className="h-auto w-full select-none rounded-2xl border border-line bg-gradient-to-b from-panel-2/60 to-bg">
        <defs>
          <linearGradient id="char-shine" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="#fff" stopOpacity=".28" /><stop offset=".55" stopColor="#fff" stopOpacity="0" />
          </linearGradient>
          <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor={day ? "#7dd3fc" : "#0b1026"} /><stop offset="1" stopColor={day ? "#e0f2fe" : "#312e81"} />
          </linearGradient>
          <radialGradient id="lamp"><stop offset="0" stopColor="#fde68a" stopOpacity=".55" /><stop offset="1" stopColor="#fde68a" stopOpacity="0" /></radialGradient>
          <radialGradient id="radar-sweep" cx="0" cy="0" r="1"><stop offset="0" stopColor="rgb(var(--accent))" stopOpacity=".6" /><stop offset="1" stopColor="rgb(var(--accent))" stopOpacity="0" /></radialGradient>
        </defs>

        {/* ── Wall: window, KPI screen, clock ── */}
        <g style={{ filter: staged ? "blur(2.5px)" : undefined, transition: "filter .35s" }}>
        <rect x={0} y={0} width={SCENE_W} height={96} fill="rgb(var(--panel-2) / 0.7)" />
        <rect x={24} y={14} width={200} height={68} rx={8} fill="url(#sky)" stroke="rgb(var(--line-strong))" strokeWidth={3} />
        <line x1={124} y1={14} x2={124} y2={82} stroke="rgb(var(--line-strong))" strokeWidth={3} />
        {day ? <circle cx={186} cy={36} r={11} fill="#fde047" /> : (
          <g fill="#e0e7ff"><circle cx={186} cy={34} r={9} /><circle cx={60} cy={30} r={1.2} /><circle cx={92} cy={52} r={1} /><circle cx={150} cy={64} r={1.2} /></g>
        )}
        <g transform="translate(380,10)">
          <rect width={440} height={76} rx={12} fill="rgb(var(--bg))" stroke="rgb(var(--accent) / 0.4)" strokeWidth={1.5} />
          <text x={22} y={30} className="fill-fg font-display text-[22px] font-semibold">{working}<tspan className="fill-fg-3 text-[14px]">/{agents.length}</tspan></text>
          <text x={22} y={54} className="fill-fg-3 text-[10.5px]">{t("room.kpi.working")}</text>
          <g transform="translate(150,0)">
            <text y={28} className="fill-fg-3 text-[10.5px]">{t("room.wall.budget")}</text>
            <rect y={38} width={130} height={8} rx={4} fill="rgb(var(--panel-2))" />
            <rect y={38} width={130 * budgetPct} height={8} rx={4} fill={budgetPct > 0.8 ? "rgb(var(--warn))" : "rgb(var(--accent-2))"} />
            <text y={62} className="fill-fg-2 font-mono text-[10px]">{fmtCompact(room.ai.used, locale)} / {fmtCompact(room.ai.budget, locale)}</text>
          </g>
          <g transform="translate(310,0)">
            <text y={28} className="fill-fg-3 text-[10.5px]">{t("room.wall.appliedToday")}</text>
            <text y={58} className="fill-ok font-display text-[24px] font-semibold">{fmtNumber(appliedToday(agents, now), locale)}</text>
          </g>
        </g>
        <text x={1104} y={52} textAnchor="end" className="fill-fg-3 text-[11px]">
          {nextWake ? t("room.wall.next", { at: new Date(nextWake).toLocaleTimeString(locale === "fr" ? "fr-FR" : "en-US", { hour: "2-digit", minute: "2-digit" }) }) : t("room.wall.none")}
        </text>
        <Clock now={now} />

        {/* ── Zones ── */}
        <ZoneBox id="lounge" label={t("room.zone.lounge")} />
        <ZoneBox id="radar" label={t("room.zone.radar")} />
        <ZoneBox id="desks" label={t("room.zone.desks")} />
        <ZoneBox id="infirmary" label={t("room.zone.infirmary")} />
        <ZoneBox id="closet" label={t("room.zone.closet")} dim />
        <ZoneBox id="workshop" label={t("room.zone.workshop")} />
        <ZoneBox id="aws" label={t("room.zone.aws")} />

        {/* Lounge: sofas, plant, lamp */}
        {[222, 286].map((y) => (
          <g key={y}>
            <rect x={40} y={y - 40} width={316} height={18} rx={8} fill="rgb(var(--accent-2) / 0.18)" />
            <rect x={36} y={y - 22} width={324} height={14} rx={6} fill="rgb(var(--accent-2) / 0.28)" />
          </g>
        ))}
        <g transform="translate(362,300)"><line x1={0} y1={0} x2={0} y2={44} stroke="rgb(var(--fg-3))" strokeWidth={2} /><path d="M-9,0 h18 l-5,-12 h-8z" fill="#fbbf24" /></g>
        <g transform="translate(40,334)"><rect x={-8} y={-8} width={16} height={12} rx={3} fill="rgb(var(--fg-3))" /><path d="M0,-8 q-12,-14 -4,-24 M0,-8 q10,-16 4,-26 M0,-8 q2,-18 -1,-22" stroke="rgb(var(--ok))" strokeWidth={3} fill="none" strokeLinecap="round" /></g>

        {/* Radar */}
        <g transform={`translate(${RADAR.x},${RADAR.y})`}>
          <circle r={56} fill="rgb(var(--bg))" stroke="rgb(var(--accent) / 0.5)" strokeWidth={1.5} />
          <circle r={36} fill="none" stroke="rgb(var(--accent) / 0.25)" /><circle r={16} fill="none" stroke="rgb(var(--accent) / 0.25)" />
          <line x1={-56} y1={0} x2={56} y2={0} stroke="rgb(var(--accent) / 0.15)" /><line x1={0} y1={-56} x2={0} y2={56} stroke="rgb(var(--accent) / 0.15)" />
          {scanning.length > 0 && (
            <g className={cn(!reduced && "animate-spin-slow")} style={{ transformOrigin: "0px 0px", animationDuration: "3s" }}>
              <path d="M0,0 L56,0 A56,56 0 0,0 39.6,-39.6 Z" fill="url(#radar-sweep)" />
            </g>
          )}
          {minPct != null && (
            <circle r={63} fill="none" stroke="rgb(var(--accent))" strokeWidth={4} strokeLinecap="round" transform="rotate(-90)"
              strokeDasharray={`${(2 * Math.PI * 63 * minPct) / 100} ${2 * Math.PI * 63}`} style={{ transition: "stroke-dasharray .8s" }} />
          )}
          {minPct != null && <text y={84} textAnchor="middle" className="fill-accent font-mono text-[12px] font-semibold">{Math.floor(minPct)} %</text>}
          {/* one blip per 10 % scanned, each agent's own scan */}
          {!reduced && scanning.flatMap((a) => Array.from({ length: Math.ceil((a.run?.scan?.percent ?? 0) / 10) }, (_, i) => {
            const ang = hash01(`${a.id}${i}`) * Math.PI * 2;
            const r = 10 + hash01(`${i}${a.id}`) * 40;
            return (
              <circle key={`${a.id}-${i}`} cx={r * Math.cos(ang)} cy={r * Math.sin(ang)} r={2.5} fill="rgb(var(--accent))" className="animate-blip-ping"
                style={{ ...box, animationDelay: `${(i * 0.37) % 1.2}s` }} />
            );
          }))}
        </g>
        {/* beams from the dish to every agent scanning */}
        {scanning.map((a) => {
          const p = track.pos[a.id];
          return p ? <line key={a.id} x1={RADAR.x} y1={RADAR.y} x2={p.x} y2={p.y - 50} stroke="rgb(var(--accent))" strokeWidth={1.5}
            strokeDasharray="4 6" className={cn(!reduced && "animate-beam-pulse")} opacity={0.4} /> : null;
        })}

        {/* Shared-scan links between agents riding the same scan */}
        {[...shared.values()].filter((g) => g.length > 1).map((g) => {
          const pts = g.map((a) => track.pos[a.id]).filter(Boolean).map((p) => `${p.x},${p.y - 40}`).join(" ");
          return <polyline key={g[0].id} points={pts} fill="none" stroke="rgb(var(--accent))" strokeWidth={2} strokeDasharray="2 8" strokeLinecap="round" className={cn(!reduced && "animate-flow")} />;
        })}

        {/* Workshop: belt to the AWS cloud */}
        <rect x={330} y={BELT_Y - 7} width={600} height={14} rx={7} fill="rgb(var(--panel-2))" stroke="rgb(var(--line-strong))" />
        <line x1={338} y1={BELT_Y} x2={922} y2={BELT_Y} stroke="rgb(var(--fg-3) / 0.5)" strokeWidth={2} strokeDasharray="8 10" className={cn(beltOn && !reduced && "animate-flow")} />
        {beltOn && !reduced && Array.from({ length: Math.min(5, Math.max(1, Math.round((track.applied?.n ?? 0) / 10))) }, (_, i) => (
          <rect key={`${track.applied?.at}-${i}`} x={340} y={BELT_Y - 14} width={12} height={9} rx={2} fill="rgb(var(--ok))" className="animate-travel"
            style={{ "--dx": "580px", animationDelay: `${i * 0.25}s` } as CSSProperties} />
        ))}

        {/* AWS cloud */}
        <g transform={`translate(${CLOUD.x},${CLOUD.y})`}>
          <g key={track.applied?.at ?? 0} className={cn(beltOn && !reduced && "animate-cloud-pulse")} style={box}>
            <path d="M-80,30 a34,34 0 0,1 8,-62 a46,46 0 0,1 84,-10 a38,38 0 0,1 66,30 a32,32 0 0,1 -10,42 z"
              fill={beltOn ? "rgb(var(--accent) / 0.25)" : "rgb(var(--info) / 0.12)"} stroke="rgb(var(--info) / 0.6)" strokeWidth={2} />
            <text y={14} textAnchor="middle" className="fill-fg-2 font-display text-[20px] font-bold tracking-wide">AWS</text>
          </g>
          {sparks && !reduced && Array.from({ length: 6 }, (_, i) => (
            <circle key={`${track.failed?.at}-${i}`} cx={-10 + i * 6} cy={34} r={2.4} fill="rgb(var(--bad))" className="animate-spark"
              style={{ "--sx": `${(i - 2.5) * 14}px`, "--sy": `${20 + (i % 3) * 8}px` } as CSSProperties} />
          ))}
          {sparks && <text y={70} textAnchor="middle" className="fill-bad text-[11px]">{t("room.bubble.failed", { n: track.failed?.n ?? 0 })}</text>}
        </g>

        {/* Infirmary: cross + beds */}
        <g transform="translate(270,392)"><rect x={-9} y={-3} width={18} height={6} rx={1} fill="rgb(var(--bad))" /><rect x={-3} y={-9} width={6} height={18} rx={1} fill="rgb(var(--bad))" /></g>

        {/* Lighting: the office dims when nobody works, the lounge lamp stays on */}
        {!anyBusy && <rect x={0} y={96} width={SCENE_W} height={SCENE_H - 96} fill="rgb(0 0 0 / 0.28)" pointerEvents="none" />}
        <circle cx={362} cy={292} r={70} fill="url(#lamp)" pointerEvents="none" />

        {/* Characters: chairs behind, desks in front so seated agents sit at a real computer */}
        {placed.filter((p) => p.zone === "desks" && p.index < 8).map((p) => (
          <g key={`chair-${p.agent.id}`} fill="rgb(var(--line-strong))">
            <rect x={p.x - 26} y={p.y - 44} width={6} height={32} rx={3} />
            <rect x={p.x - 22} y={p.y - 12} width={28} height={4} rx={2} />
            <rect x={p.x - 9} y={p.y - 8} width={3} height={8} />
            <circle cx={p.x - 16} cy={p.y + 1} r={2} /><circle cx={p.x} cy={p.y + 1} r={2} />
          </g>
        ))}
        {placed.map((p) => {
          const pos = track.pos[p.agent.id] ?? { x: p.x, y: p.y, movedAt: 0, flip: false };
          const a = p.agent;
          const l = track.life[a.id] ?? {};
          const recent = (at?: number, ms = FIRE_MS) => at !== undefined && now - at < ms;
          const leaving = recent(l.fired);
          const back = recent(l.rehired);
          const seated = p.zone === "desks" && p.index < 8;
          const scanningNow = a.activity === "scanning" || a.state === "waiting";
          const phase = a.activity ? t(`room.activity.${a.activity}` as TKey) : "";
          const gesture = recent(l.scratched, 2600) ? { kind: "scratch" as const, at: l.scratched! }
            : recent(l.picked, 1800) ? { kind: "pick" as const, at: l.picked! } : null;
          const onStage = stage?.id === a.id;
          return (
            <Character key={a.id} agent={a} x={pos.x} y={pos.y} flip={seated ? false : scanningNow ? pos.x > RADAR.x : pos.flip}
              walkKey={pos.movedAt} reduced={reduced} selected={onStage}
              pose={seated ? "seated" : "stand"} typing={seated && a.state === "working"}
              carry={leaving ? "box" : scanningNow ? "tablet" : null} mood={leaving ? "sad" : back || onStage ? "happy" : "normal"}
              look={onStage && stage.phase !== "closing" ? "awake" : "auto"} bang={onStage && stage.phase === "wake"}
              hopKey={(hops[a.id] ?? 0) * 2 + (back ? 1 : 0)} hopKind={back && !hops[a.id] ? "small" : "spin"}
              gesture={gesture} moveMs={leaving ? 2400 : 1500}
              onOpen={() => greet(a.id)} onHover={(on) => setHover(on && !stage ? a.id : null)}
              label={t("room.a11y.character", { name: a.name, state: t(`room.state.${a.state}` as TKey), phase })} />
          );
        })}
        {/* confetti for a rehired agent */}
        {!reduced && placed.filter((p) => (track.life[p.agent.id]?.rehired ?? -1e15) > now - 1200).map((p) => {
          const pos = track.pos[p.agent.id] ?? p;
          return Array.from({ length: 14 }, (_, i) => {
            const ang = hash01(`${p.agent.id}c${i}`) * Math.PI * 2;
            const dist = 30 + hash01(`c${i}${p.agent.id}`) * 40;
            return (
              <rect key={`${p.agent.id}-cf-${i}`} x={pos.x} y={pos.y - 70} width={3} height={5}
                fill={["rgb(var(--accent))", "rgb(var(--accent-2))", "rgb(var(--ok))", "#fbbf24"][i % 4]} className="animate-confetti"
                style={{ "--cx": `${Math.cos(ang) * dist}px`, "--cy": `${Math.sin(ang) * dist - 20}px` } as CSSProperties} />
            );
          });
        })}
        {Array.from({ length: 8 }, (_, i) => {
          const d = deskSlot(i);
          const who = [...deskOf.entries()].find(([, idx]) => idx === i)?.[0];
          const a = who ? byId.get(who) : undefined;
          const job = a?.run?.ai_job;
          const conf = job?.confidence ?? {};
          const total = (conf.high ?? 0) + (conf.medium ?? 0) + (conf.low ?? 0);
          return (
            <g key={i}>
              {/* desk top + front panel hide the seated agent's legs */}
              <rect x={d.x - 14} y={d.y - 24} width={80} height={5} rx={2} fill="rgb(var(--panel-2))" stroke="rgb(var(--line-strong))" />
              <rect x={d.x - 10} y={d.y - 19} width={72} height={19} rx={2} fill="rgb(var(--panel-2) / 0.9)" stroke="rgb(var(--line))" />
              <rect x={d.x + 6} y={d.y - 28} width={26} height={4} rx={1} fill="rgb(var(--line-strong))" />
              <g transform={`translate(${d.x + 22},${d.y - 78})`}>
                <rect width={46} height={32} rx={3} fill={a ? "rgb(var(--bg))" : "rgb(var(--panel-2))"} stroke={a ? "rgb(var(--accent) / 0.7)" : "rgb(var(--line-strong))"} />
                <rect x={20} y={32} width={6} height={22} fill="rgb(var(--line-strong))" />
                {a && a.state === "working" && (
                  <g clipPath={`url(#screen-${i})`}>
                    <g className={cn(!reduced && "animate-code-scroll")}>
                      {Array.from({ length: 12 }, (_, k) => (
                        <rect key={k} x={4 + (k % 3) * 3} y={4 + k * 6} width={10 + hash01(`${a.id}${k}`) * 24} height={2.4} rx={1}
                          fill={["rgb(var(--accent))", "rgb(var(--accent-2))", "rgb(var(--ok))", "rgb(var(--fg-3))"][k % 4]} opacity={0.8} />
                      ))}
                    </g>
                  </g>
                )}
                <clipPath id={`screen-${i}`}><rect x={2} y={2} width={42} height={20} /></clipPath>
                {job && (
                  <>
                    <rect x={3} y={23} width={40} height={3} rx={1.5} fill="rgb(var(--panel-2))" />
                    <rect x={3} y={23} width={40 * Math.min(1, job.processed / Math.max(1, job.total))} height={3} rx={1.5} fill="rgb(var(--accent))" style={{ transition: "width .8s" }} />
                    {(["high", "medium", "low"] as const).map((k, j) => (
                      <circle key={k} cx={7 + j * 6} cy={29} r={1.8} fill={`rgb(var(${k === "high" ? "--ok" : k === "medium" ? "--warn" : "--bad"}) / ${total ? 0.3 + (0.7 * (conf[k] ?? 0)) / total : 0.2})`} />
                    ))}
                  </>
                )}
              </g>
            </g>
          );
        })}
        <g transform="translate(1170,124)"><path d="M-8,-12 h16 l-2,14 h-12z" fill="rgb(var(--panel-2))" stroke="rgb(var(--line-strong))" /></g>
        {track.superseded.filter((s) => now - s.at < FX_MS && !reduced).map((s) => {
          const p = track.pos[s.id];
          return p ? (
            <rect key={`${s.id}-${s.at}`} x={p.x + 20} y={p.y - 60} width={10} height={13} rx={1.5} fill="rgb(var(--fg))" className="animate-fly-bin"
              style={{ "--bx": `${1170 - p.x - 20}px`, "--by": `${124 - p.y + 50}px` } as CSSProperties} />
          ) : null;
        })}

        {/* Bubbles on top */}
        {visible.map(([id, b]) => {
          const p = track.pos[id];
          return p ? <Bubble key={`${id}-${b.born}`} x={p.x} y={p.y} text={b.text} kind={b.spec.kind} reduced={reduced} /> : null;
        })}

        {/* Hover card */}
        {hovered && hp && !stage && (
          <foreignObject x={Math.min(Math.max(hp.x + 34, 8), SCENE_W - 248)} y={Math.min(Math.max(hp.y - 150, 100), SCENE_H - 130)} width={240} height={124} pointerEvents="none">
            <div className="h-full rounded-xl border border-line bg-panel/95 p-3 text-left shadow-2xl backdrop-blur">
              <div className="flex items-center gap-1.5">
                <span className="truncate font-display text-sm font-semibold">{hovered.name}</span>
                <Badge tone={MODE_META[hovered.mode].tone} className="ml-auto">{t(`room.mode.${hovered.mode}` as TKey)}</Badge>
              </div>
              <div className="mt-2"><StateLine agent={hovered} now={now} /></div>
              {workProgress(hovered) == null && hovered.steps_tail.length > 0 && (
                <p className="mt-2 line-clamp-2 text-2xs text-fg-3">{hovered.steps_tail[hovered.steps_tail.length - 1].message}</p>
              )}
            </div>
          </foreignObject>
        )}
        </g>

        {/* ── Close-up stage: dimmed office, the agent in the foreground ── */}
        {staged && from && (
          <g>
            <rect x={0} y={0} width={SCENE_W} height={SCENE_H} fill="rgb(5 8 20 / 0.62)" className={cn(!reduced && "animate-backdrop-in")}
              onClick={closeStage} />
            <ellipse cx={STAGE.x} cy={STAGE.y + 4} rx={150} ry={22} fill="rgb(var(--accent) / 0.18)" />
            <circle cx={STAGE.x} cy={STAGE.y - 170} r={210} fill="url(#lamp)" opacity={0.5} pointerEvents="none" />
            <g key={stage?.phase === "closing" ? "out" : "in"}
              className={cn(!reduced && (stage?.phase === "closing" ? "animate-stage-out" : "animate-stage-in"))}
              style={{ transformBox: "view-box", transformOrigin: `${STAGE.x}px ${STAGE.y}px`,
                "--sx": `${from.x - STAGE.x}px`, "--sy": `${from.y - STAGE.y}px`, animationDelay: stage?.phase === "closing" ? ".6s" : undefined } as CSSProperties}>
              <Character agent={staged} x={STAGE.x} y={STAGE.y} flip={false} walkKey={0} reduced={reduced} still
                typing={false} scale={5.4} label={staged.name} onOpen={() => {}} onHover={() => {}}
                look={stage?.phase === "closing" ? "asleep" : "awake"}
                mood={staged.state === "error" || !staged.enabled ? "sad" : "happy"}
                wave={stage?.phase === "open" && staged.enabled && staged.state !== "error"} />
            </g>
          </g>
        )}
      </svg>
      {staged && stage?.phase === "open" && (
        <ComicStage key={staged.id} agent={staged} reduced={reduced} onClose={closeStage} onSleep={sleepStage}
          onDesk={() => { const id = staged.id; closeStage(); onOpen(id); }} />
      )}
      <div className="sr-only" aria-live="polite">{visible.map(([id, b]) => `${byId.get(id)?.name ?? ""} : ${b.text}`).join(". ")}</div>
    </div>
  );
}
