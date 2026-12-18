import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { EChartsCoreOption } from "echarts/core";
import { CheckCircle2, Circle, ExternalLink, Loader2, Play, Settings2, XCircle } from "lucide-react";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { EChart } from "../../../components/charts/EChart";
import { Badge } from "../../../components/ui/Badge";
import { Button } from "../../../components/ui/Button";
import { ConfirmButton } from "../../../components/ui/Layout";
import { Drawer } from "../../../components/ui/Modal";
import { EmptyState, ProgressBar } from "../../../components/ui/States";
import { Tabs } from "../../../components/ui/Tabs";
import { useI18n, type TKey } from "../../../i18n";
import { api, type RoomAgent, type RoomRun } from "../../../lib/api";
import { useAuth } from "../../../lib/auth-context";
import { useChartPalette } from "../../../lib/charts";
import { cn } from "../../../lib/cn";
import { fmtCompact, fmtDate, fmtNumber, fmtRelative } from "../../../lib/format";
import { runTokens } from "../../../lib/room";
import { runTone } from "../../../lib/tones";
import { errMsg, useToast } from "../../../lib/toast-context";
import { RUN_STEPS } from "../meta";
import { AgentOrb } from "./AgentOrb";
import { StateLine } from "./AgentPod";
import { ReasoningGraph } from "./ReasoningGraph";
import { ReasoningPanel } from "./trace/ReasoningPanel";

export type RoomTab = "live" | "work" | "reasoning" | "usage";

function fmtDur(s: number | null): string {
  if (s == null) return "—";
  return s < 60 ? `${s} s` : s < 3600 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
}

function Stepper({ run }: { run: RoomRun }) {
  const { t } = useI18n();
  const idx = run.phase ? RUN_STEPS.indexOf(run.phase) : -1;
  return (
    <ol className="flex items-center gap-1">
      {RUN_STEPS.map((s, i) => {
        const done = run.status !== "running" ? run.status === "success" || i < idx : i < idx;
        const active = run.status === "running" && i === idx;
        const failed = run.status === "failed" && i === idx;
        return (
          <li key={s} className="flex flex-1 items-center gap-1">
            <div className={cn("flex items-center gap-1.5 rounded-full border px-2 py-1 text-2xs font-medium",
              active ? "border-accent/50 bg-accent/10 text-accent" : failed ? "border-bad/40 text-bad" : done ? "border-ok/30 text-ok" : "border-line text-fg-3")}>
              {active ? <Loader2 className="h-3 w-3 motion-safe:animate-spin" /> : failed ? <XCircle className="h-3 w-3" /> : done ? <CheckCircle2 className="h-3 w-3" /> : <Circle className="h-3 w-3" />}
              {t(`room.steps.${s}` as TKey)}
            </div>
            {i < RUN_STEPS.length - 1 && <span className={cn("h-px flex-1", done ? "bg-ok/40" : "bg-line")} />}
          </li>
        );
      })}
    </ol>
  );
}

function Journal({ agent }: { agent: RoomAgent }) {
  const { t, locale } = useI18n();
  const [errors, setErrors] = useState(false);
  const steps = [...agent.steps_tail].reverse().filter((s) => !errors || s.status === "failed" || s.status === "partial");
  return (
    <div>
      <div className="mb-2 flex items-center justify-between">
        <h3 className="text-sm font-semibold">{t("room.journal")}</h3>
        <label className="flex items-center gap-1.5 text-xs text-fg-2">
          <input type="checkbox" checked={errors} onChange={(e) => setErrors(e.target.checked)} className="accent-[rgb(var(--accent))]" /> {t("room.errorsOnly")}
        </label>
      </div>
      <ol className="relative space-y-3 border-l border-line pl-4">
        {steps.map((s, i) => (
          <li key={`${s.at}-${i}`} className="relative">
            <span className={cn("absolute -left-[21px] top-1 h-2.5 w-2.5 rounded-full border-2 border-panel",
              s.status === "failed" ? "bg-bad" : s.status === "running" ? "bg-accent" : s.status === "partial" ? "bg-warn" : "bg-ok")} />
            <div className="flex items-center gap-2 text-2xs text-fg-3">
              <span className="font-mono">{fmtDate(s.at, locale)}</span>
              <Badge tone={runTone(s.status === "done" ? "success" : s.status)}>{t(`room.steps.${s.step}` as TKey)}</Badge>
            </div>
            <p className="mt-0.5 text-sm text-fg-2">{s.message}</p>
          </li>
        ))}
        {!steps.length && <li className="text-sm text-fg-3">{t("room.noRun")}</li>}
      </ol>
    </div>
  );
}

function Usage({ agent }: { agent: RoomAgent }) {
  const { t, locale } = useI18n();
  const p = useChartPalette();
  const days = agent.usage_7d;
  const total = days.reduce((s, d) => s + d.input + d.output, 0);
  const saved = days.reduce((s, d) => s + d.saved, 0);
  const last = runTokens(agent.run);
  const option = useMemo<EChartsCoreOption>(() => ({
    animationDuration: 500,
    grid: { left: 44, right: 12, top: 30, bottom: 24 },
    legend: { top: 0, right: 0, icon: "roundRect", itemWidth: 10, itemHeight: 4, textStyle: { color: p.fg2, fontSize: 11 } },
    tooltip: { trigger: "axis", backgroundColor: p.panel, borderColor: p.line, textStyle: { color: p.fg, fontSize: 12 },
      valueFormatter: (v: number) => fmtNumber(v, locale) },
    xAxis: { type: "category", data: days.map((d) => fmtDate(d.day, locale, false)), axisLine: { lineStyle: { color: p.line } },
      axisTick: { show: false }, axisLabel: { color: p.fg3, fontSize: 10 } },
    yAxis: { type: "value", axisLabel: { color: p.fg3, fontSize: 10, formatter: (v: number) => fmtCompact(v, locale) },
      splitLine: { lineStyle: { color: p.alpha(p.line, 0.5), type: "dashed" } } },
    series: [
      { name: t("room.usage.input"), type: "bar", stack: "t", data: days.map((d) => d.input), barMaxWidth: 22, itemStyle: { color: p.alpha(p.accent2, 0.85) } },
      { name: t("room.usage.output"), type: "bar", stack: "t", data: days.map((d) => d.output), barMaxWidth: 22,
        itemStyle: { color: p.alpha(p.accent, 0.85), borderRadius: [4, 4, 0, 0] } },
      { name: t("room.usage.saved"), type: "line", data: days.map((d) => d.saved), smooth: 0.3, symbolSize: 6,
        lineStyle: { color: p.ok, width: 2, type: "dashed" }, itemStyle: { color: p.ok } },
    ],
  }), [days, p, t, locale]);
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-3 gap-3">
        {([["room.usage.total7d", fmtCompact(total, locale), ""], ["room.usage.saved", fmtCompact(saved, locale), "text-ok"],
          ["room.usage.lastRunTokens", fmtCompact(last, locale), "text-accent-2"]] as const).map(([k, v, c]) => (
          <div key={k} className="rounded-xl border border-line bg-panel-2/50 p-3">
            <div className="text-2xs text-fg-3">{t(k)}</div>
            <div className={cn("mt-1 font-mono text-lg font-semibold", c)}>{v}</div>
          </div>
        ))}
      </div>
      {agent.engine === "full" && (
        <div>
          <div className="mb-1 flex justify-between text-2xs text-fg-3">
            <span>{t("room.usage.perRun")}</span><span className="font-mono">{fmtCompact(last, locale)} / {fmtCompact(agent.token_budget, locale)}</span>
          </div>
          <ProgressBar value={last} max={agent.token_budget} />
        </div>
      )}
      {total || saved ? <EChart option={option} height={220} ariaLabel={t("room.usage.title")} />
        : <p className="py-6 text-center text-sm text-fg-3">{t("room.usage.none")}</p>}
    </div>
  );
}

export function AgentRoomDrawer({ agent, tab, onTab, onClose, onTrack, now }: {
  agent: RoomAgent; tab: RoomTab; onTab: (t: RoomTab) => void; onClose: () => void; onTrack: (runId: string) => void; now: number;
}) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const run = agent.run;
  const busy = agent.state === "working" || agent.state === "waiting";
  const launch = useMutation({
    mutationFn: () => api.agents.run(agent.id),
    onSuccess: () => { toast.push(t("room.started"), "ok"); qc.invalidateQueries({ queryKey: ["agents-room"] }); onTab("live"); },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const runButton = can("agents:run") && !busy && (agent.mode === "autopilot" ? (
    <ConfirmButton size="sm" variant="primary" icon={<Play className="h-4 w-4" />} title={t("room.runNow")} message={t("room.confirmAutopilot")}
      onConfirm={() => launch.mutateAsync()}>{t("room.runNow")}</ConfirmButton>
  ) : (
    <Button size="sm" variant="primary" icon={<Play className="h-4 w-4" />} loading={launch.isPending} onClick={() => launch.mutate()}>{t("room.runNow")}</Button>
  ));

  return (
    <Drawer open onClose={onClose} width="max-w-[620px]"
      title={<span className="flex items-center gap-3"><AgentOrb name={agent.name} engine={agent.engine} state={agent.state} size={36} />{agent.name}</span>}
      subtitle={agent.description || t(`room.state.${agent.state}` as TKey)}
      actions={<>
        {runButton}
        <Link to="/app/agents" className="rounded-lg p-1.5 text-fg-3 hover:bg-panel-2 hover:text-fg" title={t("room.configure")} aria-label={t("room.configure")}>
          <Settings2 className="h-4 w-4" />
        </Link>
      </>}>
      <Tabs value={tab} onChange={onTab} className="mb-5"
        tabs={(["live", "work", "reasoning", "usage"] as const).map((v) => ({ value: v, label: t(`room.tabs.${v}` as TKey) }))} />

      {tab === "live" && (
        <div className="space-y-5">
          <div className="rounded-xl border border-line bg-panel-2/40 p-4"><StateLine agent={agent} now={now} /></div>
          {busy && run ? (
            <>
              <Stepper run={run} />
              <ReasoningGraph run={run} compact />
            </>
          ) : (
            <EmptyState className="py-8" title={agent.state === "disabled" ? t("room.state.disabled") : t("room.sleepingTitle")}
              description={agent.next_run_at ? t("room.sleepingBody", { when: fmtRelative(agent.next_run_at, locale) }) : t("room.sleepingManual")}
              action={runButton || undefined} />
          )}
          {!busy && run && (
            <div className="rounded-xl border border-line p-4">
              <div className="mb-2 flex items-center justify-between">
                <span className="text-sm font-semibold">{t("room.lastRun")}</span>
                <Badge tone={runTone(run.status)}>{fmtRelative(run.started_at, locale)}</Badge>
              </div>
              <p className="text-sm text-fg-2">{run.summary || "—"}</p>
              <Button size="xs" variant="ghost" className="mt-2" icon={<ExternalLink className="h-3.5 w-3.5" />} onClick={() => onTrack(run.id)}>{t("room.openRun")}</Button>
            </div>
          )}
        </div>
      )}

      {tab === "work" && (
        agent.history.length ? (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-2xs uppercase tracking-wide text-fg-3">
                <tr><th className="py-2">{t("room.work.date")}</th><th>{t("room.work.trigger")}</th><th>{t("room.work.duration")}</th>
                  <th className="text-right">{t("room.findings")}</th><th className="text-right">{t("room.proposals")}</th><th className="text-right">{t("room.applied")}</th><th /></tr>
              </thead>
              <tbody className="divide-y divide-line">
                {agent.history.map((h) => (
                  <tr key={h.id}>
                    <td className="py-2"><Badge tone={runTone(h.status)} dot>{fmtDate(h.started_at, locale)}</Badge></td>
                    <td className="text-fg-2">{t(`room.trigger.${h.trigger === "schedule" ? "schedule" : "manual"}` as TKey)}</td>
                    <td className="font-mono text-xs text-fg-2">{fmtDur(h.duration_s)}</td>
                    <td className="text-right font-mono">{fmtNumber(h.findings, locale)}</td>
                    <td className="text-right font-mono">
                      {h.job_id && h.proposals_created ? <Link className="text-accent hover:underline" title={t("room.work.proposals")} to={`/app/remediation?job=${h.job_id}`}>{fmtNumber(h.proposals_created, locale)}</Link>
                        : fmtNumber(h.proposals_created, locale)}
                    </td>
                    <td className={cn("text-right font-mono", h.failed && "text-bad")}>{fmtNumber(h.auto_applied, locale)}{h.failed ? ` / ${h.failed}` : ""}</td>
                    <td className="text-right">
                      <button type="button" onClick={() => onTrack(h.id)} className="rounded p-1 text-fg-3 hover:text-fg" aria-label={t("room.openRun")} title={t("room.openRun")}>
                        <ExternalLink className="h-3.5 w-3.5" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <p className="py-6 text-center text-sm text-fg-3">{t("room.noRun")}</p>
      )}

      {tab === "reasoning" && (
        run ? <ReasoningPanel key={run.id} run={run} journal={<Journal agent={agent} />} />
          : <div className="space-y-6"><p className="text-sm text-fg-3">{t("room.noRun")}</p><Journal agent={agent} /></div>
      )}

      {tab === "usage" && <Usage agent={agent} />}
    </Drawer>
  );
}
