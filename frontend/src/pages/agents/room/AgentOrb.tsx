import { useId } from "react";
import type { AgentEngine, RoomState } from "../../../lib/api";
import { cn } from "../../../lib/cn";
import { initials } from "../../../lib/room";
import { ENGINE_COLOR } from "./roomMeta";

const center = { transformBox: "fill-box", transformOrigin: "center" } as const;

/** Animated avatar of an agent: breathing + "Zz" asleep, spinning ring at work, dashed ring waiting, red on error. */
export function AgentOrb({ name, engine, state, size = 64 }: { name: string; engine: AgentEngine; state: RoomState; size?: number }) {
  const id = useId().replace(/:/g, "");
  const c = ENGINE_COLOR[engine];
  const tint = state === "error" ? "--bad" : c;
  return (
    <svg width={size} height={size} viewBox="0 0 64 64" aria-hidden className={cn("shrink-0 overflow-visible", state === "disabled" && "opacity-40 grayscale")}>
      <defs>
        <radialGradient id={`g${id}`} cx="35%" cy="30%" r="75%">
          <stop offset="0%" stopColor={`rgb(var(${tint}) / 0.95)`} />
          <stop offset="100%" stopColor={`rgb(var(${tint}) / 0.45)`} />
        </radialGradient>
      </defs>
      {state === "working" && (
        <circle cx="32" cy="32" r="30" fill={`rgb(var(${c}) / 0.18)`} className="motion-safe:animate-halo" style={center} />
      )}
      <g className={cn(state === "sleeping" && "motion-safe:animate-breathe")} style={center}>
        <circle cx="32" cy="32" r="22" fill={`url(#g${id})`} />
        <circle cx="32" cy="32" r="22" fill="none" stroke="rgb(255 255 255 / 0.25)" strokeWidth="1" />
        <text x="32" y="37" textAnchor="middle" className="fill-white font-display text-[15px] font-semibold">{initials(name)}</text>
      </g>
      {state === "working" && (
        <circle cx="32" cy="32" r="28" fill="none" stroke="rgb(var(--accent))" strokeWidth="3" strokeLinecap="round"
          strokeDasharray="44 132" className="motion-safe:animate-spin-fast" style={center} />
      )}
      {state === "waiting" && (
        <circle cx="32" cy="32" r="28" fill="none" stroke="rgb(var(--info))" strokeWidth="2" strokeDasharray="4 6"
          className="motion-safe:animate-spin-slow" style={center} />
      )}
      {state === "error" && <circle cx="32" cy="32" r="28" fill="none" stroke="rgb(var(--bad))" strokeWidth="2" />}
      {state === "sleeping" && (
        <g className="fill-fg-3 font-display font-semibold">
          {[0, 1, 2].map((i) => (
            <text key={i} x={46 + i * 3} y={18 - i * 2} className="motion-safe:animate-zz text-[9px] motion-reduce:hidden" style={{ animationDelay: `${i}s` }}>z</text>
          ))}
          <text x="48" y="16" className="hidden text-[10px] motion-reduce:inline">z</text>
        </g>
      )}
    </svg>
  );
}
