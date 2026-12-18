import { Pause, Play } from "lucide-react";
import { useState } from "react";
import { Card } from "../../../components/ui/Card";
import { useI18n, type TKey } from "../../../i18n";
import type { Room } from "../../../lib/api";
import { cn } from "../../../lib/cn";
import { fmtRelative } from "../../../lib/format";

type Item = Room["feed"][number];
const keyOf = (s: Item) => `${s.run_id}|${s.at}|${s.step}|${s.status}`;
const HUES = ["--accent", "--accent-2", "--info", "--ok", "--warn"];

/** Merged live journal of every agent, newest first; Pause freezes it. */
export function ActivityWall({ feed, colorOf, onPick, className }: { feed: Item[]; colorOf: (agentId: string) => number; onPick: (agentId: string) => void; className?: string }) {
  const { t, locale } = useI18n();
  const [paused, setPaused] = useState(false);
  const [frozen, setFrozen] = useState<Item[] | null>(null);
  const shown = paused && frozen ? frozen : feed;
  // New lines since the previous render slide in and are announced (state adjusted during render, no effect).
  const [track, setTrack] = useState<{ list: Item[] | null; known: Set<string>; fresh: Set<string>; n: number }>(
    { list: null, known: new Set(), fresh: new Set(), n: 0 });
  if (track.list !== shown) {
    const keys = shown.map(keyOf);
    const fresh = track.list ? new Set(keys.filter((k) => !track.known.has(k))) : new Set<string>();
    setTrack({ list: shown, known: new Set([...track.known, ...keys]), fresh, n: fresh.size || track.n });
  }
  const fresh = track.fresh;
  const announce = track.n ? t("room.feed.new", { n: track.n }) : "";

  return (
    <Card className={cn("flex max-h-[640px] flex-col overflow-hidden", className)}>
      <div className="flex items-center justify-between border-b border-line px-4 py-3">
        <h2 className="font-display text-sm font-semibold">{t("room.feed.title")}</h2>
        <button type="button" onClick={() => { setFrozen(paused ? null : feed); setPaused(!paused); }} aria-pressed={paused}
          className="flex items-center gap-1 rounded-md px-2 py-1 text-xs text-fg-2 hover:bg-panel-2 hover:text-fg">
          {paused ? <Play className="h-3.5 w-3.5" /> : <Pause className="h-3.5 w-3.5" />}{paused ? t("room.feed.resume") : t("room.feed.pause")}
        </button>
      </div>
      <div className="sr-only" aria-live="polite">{announce}</div>
      <ol className="flex-1 space-y-0.5 overflow-y-auto p-2">
        {shown.map((s) => (
          <li key={keyOf(s)} className={cn(fresh.has(keyOf(s)) && "motion-safe:animate-drop-in")}>
            <button type="button" onClick={() => onPick(s.agent_id)} className="flex w-full gap-2.5 rounded-lg px-2 py-2 text-left hover:bg-panel-2">
              <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full" style={{ background: `rgb(var(${HUES[colorOf(s.agent_id) % HUES.length]}))` }} />
              <span className="min-w-0 flex-1">
                <span className="flex items-center gap-2 text-2xs text-fg-3">
                  <span className="truncate font-medium text-fg-2">{s.agent}</span>
                  <span className={cn(s.status === "failed" ? "text-bad" : s.status === "running" ? "text-accent" : "")}>{t(`room.steps.${s.step}` as TKey)}</span>
                  <span className="ml-auto shrink-0">{fmtRelative(s.at, locale)}</span>
                </span>
                <span className="mt-0.5 line-clamp-2 block text-xs text-fg-2">{s.message}</span>
              </span>
            </button>
          </li>
        ))}
        {!shown.length && <li className="px-2 py-8 text-center text-sm text-fg-3">{t("room.feed.empty")}</li>}
      </ol>
    </Card>
  );
}
