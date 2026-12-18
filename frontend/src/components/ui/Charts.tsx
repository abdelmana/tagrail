import { useId, useState, type ReactNode } from "react";
import { cn } from "../../lib/cn";

const toneColor = { ok: "var(--ok)", warn: "var(--warn)", bad: "var(--bad)", accent: "var(--accent)" } as const;

export function ScoreRing({
  value,
  size = 160,
  stroke = 12,
  label,
  sublabel,
}: {
  value: number | null;
  size?: number;
  stroke?: number;
  label?: ReactNode;
  sublabel?: ReactNode;
}) {
  const id = useId();
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const v = value ?? 0;
  const tone = v >= 90 ? "ok" : v >= 60 ? "warn" : "bad";
  return (
    <div className="relative inline-flex items-center justify-center" style={{ width: size, height: size }}>
      <svg width={size} height={size} className="-rotate-90">
        <defs>
          <linearGradient id={`${id}-g`} x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" style={{ stopColor: "rgb(var(--accent))" }} />
            <stop offset="100%" style={{ stopColor: `rgb(${toneColor[tone]})` }} />
          </linearGradient>
        </defs>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="rgb(var(--line))" strokeWidth={stroke} opacity={0.6} />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke={`url(#${id}-g)`}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={c}
          strokeDashoffset={c * (1 - Math.min(100, Math.max(0, v)) / 100)}
          style={{ transition: "stroke-dashoffset 1s cubic-bezier(.2,.8,.2,1)", filter: `drop-shadow(0 0 8px rgb(${toneColor[tone]} / 0.45))` }}
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
        <div className="font-display text-4xl font-semibold tracking-tight">
          {value === null ? "—" : Math.round(v)}
          {value !== null && <span className="text-lg text-fg-3">%</span>}
        </div>
        {label && <div className="label mt-1">{label}</div>}
        {sublabel && <div className="mt-0.5 text-2xs text-fg-3">{sublabel}</div>}
      </div>
    </div>
  );
}

export interface Series {
  key: string;
  label: string;
  color: string;
  values: (number | null)[];
}

export function AreaChart({
  labels,
  series,
  height = 220,
  max,
  formatY = (v: number) => String(Math.round(v)),
}: {
  labels: string[];
  series: Series[];
  height?: number;
  max?: number;
  formatY?: (v: number) => string;
}) {
  const id = useId();
  const [hover, setHover] = useState<number | null>(null);
  const W = 800;
  const H = height;
  const pad = { l: 36, r: 12, t: 12, b: 24 };
  const all = series.flatMap((s) => s.values.filter((v): v is number => v !== null));
  const top = max ?? Math.max(1, ...all) * 1.1;
  const n = Math.max(1, labels.length - 1);
  const x = (i: number) => pad.l + ((W - pad.l - pad.r) * i) / n;
  const y = (v: number) => pad.t + (H - pad.t - pad.b) * (1 - v / top);

  const path = (vals: (number | null)[]) =>
    vals.reduce((acc, v, i) => (v === null ? acc : `${acc}${acc ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`), "");

  if (labels.length === 0) return null;
  return (
    <div className="relative">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full" style={{ height }} preserveAspectRatio="none" onMouseLeave={() => setHover(null)}>
        <defs>
          {series.map((s) => (
            <linearGradient key={s.key} id={`${id}-${s.key}`} x1="0" x2="0" y1="0" y2="1">
              <stop offset="0%" style={{ stopColor: s.color, stopOpacity: 0.35 }} />
              <stop offset="100%" style={{ stopColor: s.color, stopOpacity: 0 }} />
            </linearGradient>
          ))}
        </defs>
        {[0, 0.25, 0.5, 0.75, 1].map((f) => (
          <g key={f}>
            <line x1={pad.l} x2={W - pad.r} y1={y(top * f)} y2={y(top * f)} stroke="rgb(var(--line))" strokeDasharray="3 5" opacity={0.7} />
            <text x={pad.l - 8} y={y(top * f) + 4} textAnchor="end" fontSize="11" fill="rgb(var(--fg-3))">
              {formatY(top * f)}
            </text>
          </g>
        ))}
        {series.map((s) => {
          const d = path(s.values);
          const firstIdx = s.values.findIndex((v) => v !== null);
          const lastIdx = s.values.length - 1 - [...s.values].reverse().findIndex((v) => v !== null);
          return (
            <g key={s.key}>
              {d && firstIdx >= 0 && (
                <path d={`${d}L${x(lastIdx)},${y(0)}L${x(firstIdx)},${y(0)}Z`} fill={`url(#${id}-${s.key})`} />
              )}
              <path d={d} fill="none" stroke={s.color} strokeWidth={2.2} strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
            </g>
          );
        })}
        {labels.map((_, i) => (
          <rect key={i} x={x(i) - (W / n) / 2} y={0} width={W / n} height={H} fill="transparent" onMouseEnter={() => setHover(i)} />
        ))}
        {hover !== null && <line x1={x(hover)} x2={x(hover)} y1={pad.t} y2={H - pad.b} stroke="rgb(var(--accent))" opacity={0.5} />}
        {hover !== null &&
          series.map((s) =>
            s.values[hover] !== null ? <circle key={s.key} cx={x(hover)} cy={y(s.values[hover] as number)} r={4} fill={s.color} /> : null,
          )}
        {[0, Math.floor(labels.length / 2), labels.length - 1].map((i) => (
          <text key={i} x={x(i)} y={H - 6} fontSize="11" textAnchor={i === 0 ? "start" : i === labels.length - 1 ? "end" : "middle"} fill="rgb(var(--fg-3))">
            {labels[i]}
          </text>
        ))}
      </svg>
      {hover !== null && (
        <div className="pointer-events-none absolute top-2 rounded-lg border border-line bg-panel/95 px-3 py-2 text-xs shadow-xl backdrop-blur" style={{ left: `min(calc(${(100 * x(hover)) / W}% + 8px), calc(100% - 160px))` }}>
          <div className="mb-1 font-medium">{labels[hover]}</div>
          {series.map((s) => (
            <div key={s.key} className="flex items-center gap-2 text-fg-2">
              <span className="h-2 w-2 rounded-full" style={{ background: s.color }} />
              {s.label}: <span className="font-medium text-fg">{s.values[hover] === null ? "—" : formatY(s.values[hover] as number)}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function BarList({
  items,
  formatValue = (v: number) => String(v),
  tone = "accent",
  onClick,
}: {
  items: { label: ReactNode; value: number; sub?: ReactNode; key: string }[];
  formatValue?: (v: number) => string;
  tone?: "accent" | "bad" | "warn" | "ok";
  onClick?: (key: string) => void;
}) {
  const max = Math.max(1, ...items.map((i) => i.value));
  const bar = {
    accent: "from-[rgb(var(--accent)/0.35)] to-[rgb(var(--accent-2)/0.35)]",
    bad: "from-[rgb(var(--bad)/0.35)] to-[rgb(var(--bad)/0.1)]",
    warn: "from-[rgb(var(--warn)/0.35)] to-[rgb(var(--warn)/0.1)]",
    ok: "from-[rgb(var(--ok)/0.35)] to-[rgb(var(--ok)/0.1)]",
  }[tone];
  return (
    <ul className="space-y-1.5">
      {items.map((i) => (
        <li key={i.key}>
          <button
            type="button"
            disabled={!onClick}
            onClick={() => onClick?.(i.key)}
            className={cn("group relative flex w-full items-center justify-between overflow-hidden rounded-lg px-3 py-2 text-left text-sm", onClick && "hover:ring-1 hover:ring-accent/40")}
          >
            <span className={cn("absolute inset-y-0 left-0 rounded-lg bg-gradient-to-r transition-all duration-700", bar)} style={{ width: `${(100 * i.value) / max}%` }} />
            <span className="relative min-w-0 truncate">
              {i.label}
              {i.sub && <span className="ml-2 text-xs text-fg-3">{i.sub}</span>}
            </span>
            <span className="relative ml-3 font-mono text-xs text-fg-2">{formatValue(i.value)}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

export function MiniBar({ value, className }: { value: number | null; className?: string }) {
  const v = value ?? 0;
  const c = v >= 90 ? "bg-ok" : v >= 60 ? "bg-warn" : "bg-bad";
  return (
    <div className={cn("flex items-center gap-2", className)}>
      <div className="h-1.5 w-16 overflow-hidden rounded-full bg-panel-2">
        <div className={cn("h-full rounded-full", c)} style={{ width: `${v}%` }} />
      </div>
      <span className="w-8 text-right font-mono text-2xs text-fg-2">{value === null ? "—" : Math.round(v)}</span>
    </div>
  );
}
