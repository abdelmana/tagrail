import { ArrowRight, Minus, Plus } from "lucide-react";
import type { Change } from "../../lib/api";
import { cn } from "../../lib/cn";
import { ConfidenceBar, EvidenceList, SourceBadge } from "../ai/kit";

export function TagList({
  tags,
  highlight = [],
  hidePrefixes = ["aws:"],
  max,
}: {
  tags: Record<string, string>;
  highlight?: string[];
  hidePrefixes?: string[];
  max?: number;
}) {
  const entries = Object.entries(tags)
    .filter(([k]) => !hidePrefixes.some((p) => k.startsWith(p)))
    .sort(([a], [b]) => a.localeCompare(b));
  const shown = max ? entries.slice(0, max) : entries;
  return (
    <div className="flex flex-wrap gap-1.5">
      {shown.map(([k, v]) => (
        <span
          key={k}
          className={cn(
            "inline-flex max-w-full items-center overflow-hidden rounded-md border font-mono text-2xs",
            highlight.includes(k) ? "border-bad/40" : "border-line",
          )}
        >
          <span className={cn("px-1.5 py-0.5", highlight.includes(k) ? "bg-bad/10 text-bad" : "bg-panel-2 text-fg-2")}>{k}</span>
          <span className="truncate px-1.5 py-0.5 text-fg">{v || "∅"}</span>
        </span>
      ))}
      {max && entries.length > max && <span className="text-2xs text-fg-3">+{entries.length - max}</span>}
    </div>
  );
}

export function ChangeList({ changes, compact }: { changes: Change[]; compact?: boolean }) {
  return (
    <ul className={cn(compact ? "space-y-1.5" : "space-y-2.5")}>
      {changes.map((c, i) => (
        <li key={`${c.key}-${i}`} className="font-mono text-xs">
          <div className="flex flex-wrap items-center gap-2">
            {c.op === "remove" ? <Minus className="h-3.5 w-3.5 text-bad" /> : <Plus className="h-3.5 w-3.5 text-ok" />}
            <span className="font-semibold text-fg">{c.key}</span>
            {c.op === "set" && (
              <>
                <span className={cn("rounded px-1.5 py-0.5", c.from ? "bg-bad/10 text-bad line-through" : "text-fg-3")}>{c.from ?? "∅"}</span>
                <ArrowRight className="h-3 w-3 text-fg-3" />
                <span className={cn("rounded px-1.5 py-0.5", c.source === "ai" ? "bg-accent-2/10 text-accent-2" : "bg-ok/10 text-ok")}>{c.to}</span>
              </>
            )}
            {!compact && (
              <span className="ml-auto flex items-center gap-2 font-sans">
                <SourceBadge source={c.source} />
                <ConfidenceBar value={c.confidence} className="w-32" />
              </span>
            )}
          </div>
          {!compact && (
            <div className="pl-5 font-sans">
              <EvidenceList evidence={c.evidence} max={2} />
              {c.reason && c.source === "rule" && <p className="mt-0.5 text-2xs text-fg-3">{c.reason}</p>}
            </div>
          )}
        </li>
      ))}
    </ul>
  );
}
