import { useI18n, type TKey } from "../../../i18n";
import type { RoomAgent } from "../../../lib/api";
import { cn } from "../../../lib/cn";
import { fmtCompact, fmtNumber, fmtRelative } from "../../../lib/format";
import { fmtCountdown, runTokens, workProgress } from "../../../lib/room";
import { Badge } from "../../../components/ui/Badge";
import { ProgressBar } from "../../../components/ui/States";
import { AgentOrb } from "./AgentOrb";
import { ACTIVITY_ICON, STATE_META } from "./roomMeta";
import { MODE_META } from "../meta";

export function StateLine({ agent, now }: { agent: RoomAgent; now: number }) {
  const { t, locale } = useI18n();
  const meta = STATE_META[agent.state];
  if (agent.state === "working" && agent.activity) {
    const Icon = ACTIVITY_ICON[agent.activity];
    const p = workProgress(agent);
    return (
      <div className="space-y-1.5">
        <div className="flex items-center gap-1.5 text-xs font-medium text-accent">
          <Icon className="h-3.5 w-3.5" /> {t(`room.activity.${agent.activity}` as TKey)}
          {p && <span className="ml-auto font-mono tabular-nums text-fg-2">{Math.floor((100 * p.value) / p.max)}%</span>}
        </div>
        {p ? <ProgressBar value={p.value} max={p.max} /> : (
          <div className="relative h-1.5 overflow-hidden rounded-full bg-panel-2">
            <div className="absolute inset-y-0 w-1/3 rounded-full bg-accent motion-safe:animate-indeterminate" />
          </div>
        )}
      </div>
    );
  }
  const Icon = meta.icon;
  let text = t(`room.state.${agent.state}` as TKey);
  if (agent.state === "sleeping") {
    text = agent.next_run_at ? t("room.nextRun", { d: fmtCountdown(new Date(agent.next_run_at).getTime() - now, locale) }) : t("room.noSchedule");
  } else if (agent.state === "error") {
    text = t("room.failedAgo", { when: fmtRelative(agent.run?.finished_at ?? agent.last_run_at, locale) });
  }
  return <div className={cn("flex items-center gap-1.5 text-xs", meta.text)}><Icon className="h-3.5 w-3.5 shrink-0" /><span className="truncate">{text}</span></div>;
}

export function AgentPod({ agent, now, onOpen }: { agent: RoomAgent; now: number; onOpen: () => void }) {
  const { t, locale } = useI18n();
  const meta = STATE_META[agent.state];
  const r = agent.run;
  const ModeIcon = MODE_META[agent.mode].icon;
  const tokens = runTokens(r);
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-label={t("room.podLabel", { name: agent.name, state: t(`room.state.${agent.state}` as TKey) })}
      className={cn(
        "group relative flex w-60 flex-col gap-3 rounded-2xl border bg-panel/70 p-4 text-left backdrop-blur-md transition",
        "hover:-translate-y-0.5 hover:shadow-card focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent motion-reduce:transition-none",
        meta.ring, agent.state === "working" && "shadow-glow",
      )}
    >
      <div className="flex items-center gap-3">
        <AgentOrb name={agent.name} engine={agent.engine} state={agent.state} size={56} />
        <div className="min-w-0 flex-1">
          <div className="truncate font-display text-sm font-semibold">{agent.name}</div>
          <div className="mt-1 flex flex-wrap gap-1">
            <Badge tone={MODE_META[agent.mode].tone}><ModeIcon className="h-3 w-3" />{t(`room.mode.${agent.mode}` as TKey)}</Badge>
            <Badge tone={agent.engine === "full" ? "violet" : "neutral"}>{t(`room.engine.${agent.engine}` as TKey)}</Badge>
            {tokens > 0 && (
              <span className="rounded-full bg-accent-2/10 px-1.5 py-0.5 font-mono text-2xs text-accent-2" title={t("room.usage.lastRunTokens")}>
                {fmtCompact(tokens, locale)} tk
              </span>
            )}
          </div>
        </div>
      </div>
      <StateLine agent={agent} now={now} />
      <div className="grid grid-cols-3 gap-1 border-t border-line pt-2.5 text-center">
        {([["findings", r?.findings], ["proposals", r?.ai_job?.proposals ?? r?.proposals_created], ["applied", r?.progress.apply?.applied ?? r?.auto_applied]] as const)
          .map(([k, v]) => (
            <div key={k}>
              <div className="font-mono text-sm font-semibold tabular-nums">{fmtNumber(v ?? null, locale)}</div>
              <div className="text-2xs text-fg-3">{t(`room.${k}` as TKey)}</div>
            </div>
          ))}
      </div>
    </button>
  );
}
