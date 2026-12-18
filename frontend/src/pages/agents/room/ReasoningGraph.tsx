import { useEffect, useRef, useState, type ReactNode } from "react";
import { Badge } from "../../../components/ui/Badge";
import { useI18n, type TKey } from "../../../i18n";
import type { RoomRun } from "../../../lib/api";
import { cn } from "../../../lib/cn";
import { fmtNumber } from "../../../lib/format";
import { buildGraph, useReducedMotion, type GraphNodeId } from "../../../lib/room";

const W = 120;
const H = 34;
const COL = [8, 196, 384, 572];
const COLOR: Record<GraphNodeId, string> = {
  resources: "--fg-2", rules: "--info", skills: "--accent", neighbours: "--ok", ai: "--accent-2", none: "--fg-3",
  proposals: "--accent", applied: "--ok", held: "--warn", failed: "--bad", pending: "--info",
};
const LABEL: Record<GraphNodeId, TKey> = {
  resources: "room.graph.resources", rules: "room.graph.rules", skills: "room.graph.skills", neighbours: "room.graph.neighbours",
  ai: "room.graph.ai", none: "room.graph.none", proposals: "room.graph.proposals", applied: "room.graph.applied",
  held: "room.graph.held", failed: "room.graph.failed", pending: "room.graph.pending",
};
const center = { transformBox: "fill-box", transformOrigin: "center" } as const;

/** Counter easing towards its target (400 ms), instant under reduced motion. */
function useTween(target: number): number {
  const reduced = useReducedMotion();
  const [v, setV] = useState(target);
  const from = useRef(target);
  useEffect(() => {
    if (reduced) return;
    const start = performance.now();
    const a = from.current;
    let raf = 0;
    const step = (t: number) => {
      const k = Math.min(1, (t - start) / 400);
      const val = Math.round(a + (target - a) * (1 - (1 - k) ** 3));
      from.current = val;
      setV(val);
      if (k < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [target, reduced]);
  return reduced ? target : v;
}

function Count({ value, x, y }: { value: number; x: number; y: number }) {
  const { locale } = useI18n();
  const v = useTween(value);
  return <text x={x} y={y} textAnchor="end" className="fill-fg font-mono text-[12px] font-semibold">{fmtNumber(v, locale)}</text>;
}

type Pos = { x: number; y: number };

function Node({ id, pos, value, active, onPick }: { id: GraphNodeId; pos: Pos; value: number; active: boolean; onPick?: (id: GraphNodeId) => void }) {
  const { t } = useI18n();
  const c = COLOR[id];
  const pick = onPick && value ? () => onPick(id) : undefined;
  return (
    <g role={pick ? "button" : undefined} tabIndex={pick ? 0 : undefined} aria-label={pick ? t("trace.pickNode", { node: t(LABEL[id]) }) : undefined}
      onClick={pick} onKeyDown={pick ? (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } } : undefined}
      className={cn(pick && "cursor-pointer outline-none hover:brightness-125 focus-visible:brightness-150")}>
      {active && <rect x={pos.x - 4} y={pos.y - 4} width={W + 8} height={H + 8} rx={13} fill={`rgb(var(${c}) / 0.25)`} className="motion-safe:animate-halo" style={center} />}
      <rect x={pos.x} y={pos.y} width={W} height={H} rx={10} fill="rgb(var(--panel-2))" stroke={`rgb(var(${c}) / ${value ? 0.9 : 0.35})`} strokeWidth={1.5} />
      <rect x={pos.x} y={pos.y + 8} width={3} height={H - 16} rx={1.5} fill={`rgb(var(${c}))`} />
      <text x={pos.x + 10} y={pos.y + H / 2 + 4} className={cn("text-[11px]", value ? "fill-fg-2" : "fill-fg-3")}>{t(LABEL[id])}</text>
      <Count value={value} x={pos.x + W - 8} y={pos.y + H / 2 + 4} />
    </g>
  );
}

function Edge({ from, to, count, max, color, flowing }: { from: Pos; to: Pos; count: number; max: number; color: string; flowing: boolean }) {
  const x1 = from.x + W, y1 = from.y + H / 2, x2 = to.x, y2 = to.y + H / 2, mx = (x1 + x2) / 2;
  const d = `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`;
  if (!count) return <path d={d} fill="none" stroke="rgb(var(--line))" strokeWidth={1} strokeDasharray="3 4" />;
  const w = 2 + (14 * count) / Math.max(1, max);
  return (
    <g>
      <path d={d} fill="none" stroke={`rgb(var(${color}) / 0.3)`} strokeWidth={w} strokeLinecap="round" />
      {flowing && <path d={d} fill="none" stroke={`rgb(var(${color}))`} strokeWidth={2} strokeDasharray="2 10" strokeLinecap="round" className="motion-safe:animate-flow" />}
    </g>
  );
}

/** Live flow of a run: resources → stage that answered → proposals → outcome. Pure SVG. */
export function ReasoningGraph({ run, compact, onPick }: { run: RoomRun; compact?: boolean; onPick?: (id: GraphNodeId) => void }) {
  const { t, locale } = useI18n();
  const g = buildGraph(run);
  const n = g.nodes;
  const colY = (count: number, i: number, gap: number) => 130 - ((count - 1) * gap) / 2 + i * gap - H / 2;
  const pos = {} as Record<GraphNodeId, Pos>;
  pos.resources = { x: COL[0], y: colY(1, 0, 0) };
  g.sources.forEach((s, i) => { pos[s] = { x: COL[1], y: colY(g.sources.length, i, 50) }; });
  pos.proposals = { x: COL[2], y: colY(1, 0, 0) };
  g.outcomes.forEach((s, i) => { pos[s] = { x: COL[3], y: colY(g.outcomes.length, i, 56) }; });
  const maxIn = Math.max(...g.sources.map((s) => n[s]));
  const maxOut = Math.max(...g.outcomes.map((s) => n[s]), 1);
  const conf = g.confidence;
  const confTotal = conf.high + conf.medium + conf.low;
  const aria = t("room.graph.aria", { n: n.resources, p: n.proposals, a: n.applied, h: n.held, f: n.failed });
  if (!n.resources && !run.ai_job) return <p className="py-6 text-center text-sm text-fg-3">{t("room.graph.empty")}</p>;
  return (
    <div>
      <svg viewBox="0 0 700 260" role="img" aria-label={aria} className={cn("w-full", compact ? "max-h-56" : "max-h-80")}>
        {g.sources.map((s) => (
          <Edge key={`r-${s}`} from={pos.resources} to={pos[s]} count={n[s]} max={maxIn} color={COLOR[s]} flowing={g.active === "think"} />
        ))}
        {!g.observeOnly && g.sources.filter((s) => s !== "none").map((s) => (
          <Edge key={`${s}-p`} from={pos[s]} to={pos.proposals} count={n[s] && n.proposals ? n[s] : 0} max={maxIn} color={COLOR[s]} flowing={g.active === "think"} />
        ))}
        {!g.observeOnly && g.outcomes.map((o) => (
          <Edge key={`p-${o}`} from={pos.proposals} to={pos[o]} count={n[o]} max={maxOut} color={COLOR[o]} flowing={g.active === "apply"} />
        ))}
        <Node id="resources" pos={pos.resources} value={n.resources} active={false} onPick={onPick} />
        {g.sources.map((s) => <Node key={s} id={s} pos={pos[s]} value={n[s]} active={g.active === "think" && s === "ai" && n.ai > 0} onPick={onPick} />)}
        {g.observeOnly ? (
          <text x={COL[2]} y={134} className="fill-fg-3 text-[12px]">{t("room.graph.observeOnly")}</text>
        ) : (
          <>
            <Node id="proposals" pos={pos.proposals} value={n.proposals} active={g.active === "think"} onPick={onPick} />
            {confTotal > 0 && (
              <g>
                {(["high", "medium", "low"] as const).reduce<{ x: number; els: ReactNode[] }>((acc, k) => {
                  const w = (W * conf[k]) / confTotal;
                  acc.els.push(<rect key={k} x={acc.x} y={pos.proposals.y + H + 6} width={w} height={5}
                    fill={`rgb(var(${k === "high" ? "--ok" : k === "medium" ? "--warn" : "--bad"}))`}><title>{`${t(`room.graph.${k}` as TKey)} : ${fmtNumber(conf[k], locale)}`}</title></rect>);
                  return { x: acc.x + w, els: acc.els };
                }, { x: pos.proposals.x, els: [] }).els}
                <text x={pos.proposals.x} y={pos.proposals.y + H + 24} className="fill-fg-3 text-[10px]">{t("room.graph.confidence")}</text>
              </g>
            )}
            {g.outcomes.map((o) => <Node key={o} id={o} pos={pos[o]} value={n[o]} active={g.active === "apply" && o === "applied"} onPick={onPick} />)}
          </>
        )}
      </svg>
      <table className="sr-only">
        <tbody>
          {(Object.keys(n) as GraphNodeId[]).map((k) => <tr key={k}><th>{t(LABEL[k])}</th><td>{n[k]}</td></tr>)}
        </tbody>
      </table>
      {(run.ai_job?.notes.length || Object.keys(g.heldBy).length > 0) && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {run.ai_job?.notes.filter((x) => x.kind !== "done").map((x, i) => (
            <Badge key={i} tone={x.kind === "superseded" ? "info" : "warn"}>{t(`room.graph.notes.${x.kind}` as TKey, { count: x.count ?? 0 })}</Badge>
          ))}
          {Object.entries(g.heldBy).filter(([, v]) => v).map(([k, v]) => (
            <Badge key={k} tone="warn">{t("room.graph.held")} · {t(`room.graph.heldBy.${k}` as TKey)} : {v}</Badge>
          ))}
        </div>
      )}
    </div>
  );
}
