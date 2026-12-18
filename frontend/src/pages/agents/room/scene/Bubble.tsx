import { useEffect, useState } from "react";
import type { BubbleKind } from "../../../../lib/roomScene";
import { SCENE_W } from "../../../../lib/roomScene";
import { cn } from "../../../../lib/cn";

const MAX = 46;
const CHAR_W = 6.4;

/** Speech / thought bubble above a character, typed out character by character (instant under reduced motion). */
export function Bubble({ x, y, text, kind, reduced }: { x: number; y: number; text: string; kind: BubbleKind; reduced: boolean }) {
  const full = text.length > MAX ? `${text.slice(0, MAX - 1)}…` : text;
  const [n, setN] = useState(reduced ? full.length : 0);
  useEffect(() => {
    if (reduced) return;
    const id = window.setInterval(() => setN((v) => (v >= full.length ? v : v + 1)), 25);
    return () => window.clearInterval(id);
  }, [full, reduced]);
  const w = Math.max(60, full.length * CHAR_W + 22);
  const top = y - 128;
  let left = x - w / 2;
  left = Math.min(Math.max(left, 8), SCENE_W - w - 8);
  const tip = Math.min(Math.max(x, left + 14), left + w - 14);
  const stroke = kind === "error" ? "rgb(var(--bad))" : kind === "think" ? "rgb(var(--accent-2))" : "rgb(var(--accent))";
  return (
    <g className={cn(!reduced && "animate-pop-in")} style={{ transformBox: "fill-box", transformOrigin: "bottom" }} aria-hidden>
      <rect x={left} y={top} width={w} height={26} rx={12} fill="rgb(var(--panel))" stroke={stroke} strokeWidth={1.4} />
      {kind === "think" ? (
        <g fill="rgb(var(--panel))" stroke={stroke} strokeWidth={1.2}>
          <circle cx={tip - 2} cy={top + 32} r={3.5} /><circle cx={tip + 2} cy={top + 40} r={2.2} />
        </g>
      ) : (
        <path d={`M${tip - 6},${top + 25} L${tip},${top + 34} L${tip + 6},${top + 25}`} fill="rgb(var(--panel))" stroke={stroke} strokeWidth={1.4} strokeLinejoin="round" />
      )}
      {kind !== "think" && <rect x={tip - 7} y={top + 23} width={14} height={3} fill="rgb(var(--panel))" />}
      <text x={left + 11} y={top + 17} className={cn("text-[11.5px]", kind === "error" ? "fill-bad" : "fill-fg")}>{full.slice(0, reduced ? full.length : n)}</text>
    </g>
  );
}
