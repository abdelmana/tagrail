import type { CSSProperties } from "react";
import type { RoomAgent } from "../../../../lib/api";
import { cn } from "../../../../lib/cn";
import { hash01 } from "../../../../lib/roomScene";
import { ENGINE_COLOR } from "../roomMeta";

const box: CSSProperties = { transformBox: "fill-box", transformOrigin: "center" };
const feet: CSSProperties = { transformBox: "fill-box", transformOrigin: "50% 100%" };
const shoulder: CSSProperties = { transformBox: "fill-box", transformOrigin: "50% 0%" };
const SCALE = 1.35;

export type Mood = "normal" | "happy" | "sad";
export type Carry = "box" | "tablet" | null;
export interface Gesture { kind: "pick" | "scratch"; at: number }

/** An agent as a little character: colour by engine, blinking eyes, poses and props driven by its real state. */
export function Character({
  agent, x, y, flip, walkKey, reduced, typing, label, onOpen, onHover,
  pose = "stand", hopKey = 0, hopKind = "spin", mood = "normal", carry = null, gesture = null, moveMs = 1500, selected = false,
  scale = SCALE, look = "auto", wave = false, bang = false, still = false,
}: {
  agent: RoomAgent; x: number; y: number; flip: boolean; walkKey: number; reduced: boolean; typing: boolean; label: string;
  onOpen: () => void; onHover: (on: boolean) => void;
  pose?: "stand" | "seated"; hopKey?: number; hopKind?: "spin" | "small"; mood?: Mood; carry?: Carry; gesture?: Gesture | null;
  moveMs?: number; selected?: boolean; scale?: number; look?: "auto" | "awake" | "asleep"; wave?: boolean; bang?: boolean; still?: boolean;
}) {
  const c = `rgb(var(${ENGINE_COLOR[agent.engine]}))`;
  const s = agent.state;
  const asleep = look === "asleep" || (look === "auto" && s === "sleeping");
  const h = hash01(agent.id);
  const delay = `${(h * 4).toFixed(2)}s`;
  const idleDelay = `${(-h * 30).toFixed(1)}s`;
  const seated = pose === "seated";
  const sad = mood === "sad" || s === "error";
  const happy = mood === "happy" || agent.activity === "applying";
  const mouth = sad ? "M-5,-36 q5,-4 10,0" : happy ? "M-6,-40 q6,7 12,0" : asleep ? "M-2,-37 h4" : "M-4,-38 h8";
  const armL = carry === "box" ? { transform: "rotate(-70deg)" } : undefined;
  const armR = carry ? { transform: carry === "box" ? "rotate(-70deg)" : "rotate(-55deg)" } : undefined;
  const animate = (cls: string | false) => (!reduced && cls) || undefined;
  return (
    <g
      role="button" tabIndex={0} aria-label={label} aria-expanded={selected}
      onClick={onOpen} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onOpen(); } }}
      onMouseEnter={() => onHover(true)} onMouseLeave={() => onHover(false)} onFocus={() => onHover(true)} onBlur={() => onHover(false)}
      className="cursor-pointer outline-none [&:focus-visible_.focus-ring]:opacity-100"
      data-agent={agent.id}
      style={{ transform: `translate(${x}px, ${y}px)`, transition: reduced || still ? "none" : `transform ${moveMs}ms cubic-bezier(.4,0,.2,1)`,
        opacity: s === "disabled" && carry !== "box" ? 0.45 : 1, filter: s === "disabled" && carry !== "box" ? "grayscale(1)" : undefined,
        transitionProperty: "transform, opacity, filter" }}
    >
      {!seated && <ellipse rx={16} ry={5} fill="rgb(0 0 0 / 0.35)" />}
      <circle className={cn("focus-ring transition-opacity", selected ? "opacity-100" : "opacity-0")} r={46} cy={-40} fill="none"
        stroke="rgb(var(--accent))" strokeWidth={2} strokeDasharray="4 4" />
      <g key={walkKey} className={animate(walkKey > 0 && "animate-walk")}>
        <g key={`hop-${hopKey}`} className={animate(hopKey > 0 && (hopKind === "spin" ? "animate-hop" : "animate-hop-small"))} style={feet}>
          <g style={{ transform: `translate(0px, ${seated ? 8 : 0}px) scale(${flip ? -scale : scale}, ${scale})` }}>
            <g className={animate(asleep ? "animate-stretch" : !seated && "animate-bob")} style={{ ...feet, animationDelay: asleep ? idleDelay : delay }}>
              {/* legs: standing, or thighs on the chair */}
              {seated ? (
                <rect x={-4} y={-9} width={14} height={5} rx={2.5} fill="rgb(var(--fg-3))" />
              ) : (
                <>
                  <rect x={-8} y={-7} width={5} height={7} rx={2} fill="rgb(var(--fg-3))" />
                  <rect x={3} y={-7} width={5} height={7} rx={2} fill="rgb(var(--fg-3))" />
                </>
              )}
              {/* body */}
              <rect x={-12} y={-32} width={24} height={27} rx={10} fill={c} />
              <rect x={-12} y={-32} width={24} height={27} rx={10} fill="url(#char-shine)" />
              {/* arms */}
              <g style={{ ...shoulder, ...armL }}>
                <rect x={-17} y={-28} width={5} height={14} rx={2.5} fill={c}
                  className={animate(typing ? "animate-type" : asleep && "animate-arms-up")}
                  style={{ ...shoulder, animationDelay: asleep ? idleDelay : undefined }} />
              </g>
              <g style={{ ...shoulder, ...(wave ? { transform: "rotate(-140deg)" } : armR) }}>
                <rect key={gesture ? `${gesture.kind}-${gesture.at}` : wave ? "wave" : "arm"} x={12} y={-28} width={5} height={14} rx={2.5} fill={c}
                  className={animate(wave ? "animate-wave" : gesture?.kind === "pick" ? "animate-stamp" : gesture?.kind === "scratch" ? "animate-head-scratch"
                    : typing ? "animate-type" : asleep && "animate-arms-up")}
                  style={{ ...shoulder, animationDelay: typing ? ".08s" : asleep ? idleDelay : undefined }} />
              </g>
              {carry === "box" && (
                <g>
                  <rect x={-10} y={-27} width={20} height={14} rx={1.5} fill="#b08050" stroke="#7c5634" strokeWidth={0.8} />
                  <path d="M-10,-27 l4,-4 h12 l4,4" fill="#c4935f" stroke="#7c5634" strokeWidth={0.8} />
                </g>
              )}
              {carry === "tablet" && (
                <g>
                  <rect x={10} y={-34} width={11} height={14} rx={2} fill="rgb(var(--panel))" stroke="rgb(var(--fg-3))" strokeWidth={0.8} />
                  <rect x={11.5} y={-32.5} width={8} height={11} rx={1} fill="rgb(var(--info))" className={animate("animate-tablet-flicker")} />
                </g>
              )}
              {gesture?.kind === "pick" && !reduced && (
                <g key={`parcel-${gesture.at}`} className="animate-parcel-pick">
                  <rect x={14} y={-22} width={10} height={8} rx={1.5} fill="rgb(var(--ok))" />
                  <path d="M16,-18 h6 M19,-21 v6" stroke="rgb(var(--bg))" strokeWidth={1} />
                </g>
              )}
              {/* head */}
              <circle cy={-46} r={13} fill="rgb(var(--fg) / 0.92)" stroke={c} strokeWidth={2} />
              {asleep ? (
                <g stroke="rgb(var(--bg))" strokeWidth={1.4} fill="none" strokeLinecap="round">
                  <path d="M-8,-47 q3,2.5 6,0" /><path d="M2,-47 q3,2.5 6,0" />
                </g>
              ) : (
                <g className={animate("animate-blink")} style={{ ...box, animationDelay: delay }}>
                  <ellipse cx={-5} cy={-47} rx={2} ry={happy ? 2 : 2.6} fill="rgb(var(--bg))" />
                  <ellipse cx={5} cy={-47} rx={2} ry={happy ? 2 : 2.6} fill="rgb(var(--bg))" />
                </g>
              )}
              {sad && (
                <g stroke="rgb(var(--bg))" strokeWidth={1.3} strokeLinecap="round">
                  <path d="M-8,-53 l5,2" /><path d="M8,-53 l-5,2" />
                </g>
              )}
              {asleep && !reduced ? (
                <ellipse cy={-37} rx={1.5} ry={1} fill="rgb(var(--bg))" className="animate-yawn" style={{ ...box, animationDelay: idleDelay }} />
              ) : (
                <path d={mouth} stroke="rgb(var(--bg))" strokeWidth={1.6} fill="none" strokeLinecap="round" />
              )}
              {seated && (
                <ellipse cx={8} cy={-46} rx={9} ry={11} fill={c} className={animate("animate-screen-glow")} opacity={0.25} pointerEvents="none" />
              )}
              {/* mode badge */}
              {agent.mode === "autopilot" && (
                <g>
                  <line x1={0} y1={-59} x2={0} y2={-66} stroke={c} strokeWidth={1.5} />
                  <circle cy={-68} r={2.6} fill="rgb(var(--accent))" className={animate("animate-pulse")} />
                </g>
              )}
              {agent.mode === "observe" && (
                <g stroke="rgb(var(--info))" strokeWidth={1.5} fill="none"><circle cx={11} cy={-60} r={3.2} /><line x1={13.3} y1={-57.7} x2={16} y2={-55} /></g>
              )}
              {s === "error" && <text y={-64} textAnchor="middle" className="fill-bad font-display text-[13px] font-bold">!</text>}
              {gesture?.kind === "scratch" && <text key={gesture.at} x={10} y={-64} className="fill-warn font-display text-[12px] font-bold">?</text>}
              {bang && (
                <g className={animate("animate-bang")} style={box}>
                  <path d="M12,-78 l3,6 l6,-3 l-2,6 l6,2 l-6,3 l3,6 l-7,-2 l-1,7 l-4,-6 l-5,4 l1,-7 l-7,-1 l5,-5 l-4,-5 l7,0 z" fill="#fde047" stroke="#0b1020" strokeWidth={1} />
                  <text x={12} y={-63} textAnchor="middle" className="fill-[#0b1020] font-display text-[11px] font-black">!</text>
                </g>
              )}
            </g>
          </g>
        </g>
      </g>
      {asleep && !reduced && (
        <g className="fill-fg-3 font-display font-semibold">
          {[0, 1, 2].map((i) => (
            <text key={i} x={(14 + i * 4) * (scale / SCALE)} y={(-78 - i * 3) * (scale / SCALE)} className="animate-zz"
              style={{ animationDelay: `${i + h}s`, fontSize: 11 * Math.sqrt(scale / SCALE) }}>z</text>
          ))}
        </g>
      )}
      <text y={seated ? 30 : 18} textAnchor="middle" className="fill-fg-2 text-[10.5px] font-medium">
        {agent.name.length > 12 ? `${agent.name.slice(0, 11)}…` : agent.name}
      </text>
    </g>
  );
}
