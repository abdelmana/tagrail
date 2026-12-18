import { useQuery } from "@tanstack/react-query";
import { BookOpenCheck, CheckCircle2, Circle, CircleSlash, ExternalLink, Loader2, XCircle } from "lucide-react";
import { Link } from "react-router-dom";
import { TokenChip } from "../../components/ai/kit";
import { Badge } from "../../components/ui/Badge";
import { Drawer } from "../../components/ui/Modal";
import { LoadingBlock, ProgressBar } from "../../components/ui/States";
import { useI18n, type TKey } from "../../i18n";
import { accessDeniedTrips, api, guardsOf, type AgentRun } from "../../lib/api";
import { cn } from "../../lib/cn";
import { fmtDate, fmtNumber, fmtPct } from "../../lib/format";
import { runTone } from "../../lib/tones";
import { RUN_STEPS, type RunStep } from "./meta";

type StepState = "pending" | "running" | "done" | "skipped" | "failed" | "partial";

function stepState(run: AgentRun, step: RunStep): StepState {
  const last = [...run.steps].reverse().find((s) => s.step === step);
  if (last) return last.status as StepState;
  if (run.status === "running" && run.progress?.phase === step) return "running";
  return run.status === "failed" ? "skipped" : "pending";
}

function duration(from: string, to: string | null): string {
  const s = Math.max(0, Math.round(((to ? new Date(to) : new Date()).getTime() - new Date(from).getTime()) / 1000));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
}

function Kpi({ label, value, tone, sub }: { label: string; value: string; tone?: "ok" | "bad" | "accent" | "violet"; sub?: string }) {
  return (
    <div className="rounded-xl border border-line bg-panel-2/40 p-3">
      <div className="text-2xs uppercase tracking-wide text-fg-3">{label}</div>
      <div className={cn("mt-1 font-display text-2xl font-semibold tabular-nums", tone && { ok: "text-ok", bad: "text-bad", accent: "text-accent", violet: "text-accent-2" }[tone])}>{value}</div>
      {sub && <div className="text-2xs text-fg-3">{sub}</div>}
    </div>
  );
}

/** Live view of one agent run: phases, progress bars, counters and step log. */
export function RunTracker({ runId, agentName, onClose }: { runId: string; agentName: string; onClose: () => void }) {
  const { t, locale } = useI18n();
  const q = useQuery({
    queryKey: ["agent-run", runId],
    queryFn: () => api.agents.getRun(runId),
    refetchInterval: (query) => (query.state.data?.status === "running" ? 1500 : false),
    meta: { silent: true },
  });
  const run = q.data;
  const job = run?.live?.job;
  const scan = run?.live?.scan;
  const apply = run?.progress?.apply;
  const p = run?.params;
  const running = run?.status === "running";

  const stepBody = (step: RunStep) => {
    if (!run) return null;
    if (step === "scan") {
      if (p?.skip_scan) return <p className="text-xs text-fg-3">{t("agents.tracker.scanSkipped")}</p>;
      if (!scan) return null;
      return (
        <>
          <ProgressBar value={scan.done ?? 0} max={scan.total || 1} />
          <p className="mt-1 text-2xs text-fg-3">{t("agents.tracker.scanProgress", { done: scan.done ?? 0, total: scan.total ?? "?", n: fmtNumber(scan.resources ?? 0, locale) })}</p>
        </>
      );
    }
    if (step === "analyse") {
      const n = run.progress?.analyse?.findings ?? run.findings;
      return stepState(run, "analyse") === "pending" ? null
        : <p className="text-xs text-fg-2">{t("agents.tracker.findings", { n: fmtNumber(n, locale) })}{p?.target_keys?.length ? ` · ${p.target_keys.join(", ")}` : ""}</p>;
    }
    if (step === "propose" && job) {
      return (
        <>
          <ProgressBar value={job.processed} max={job.total || 1} />
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-2xs">
            <span className="text-fg-3">{t("agents.tracker.analysed", { done: fmtNumber(job.processed, locale), total: fmtNumber(job.total, locale) })}</span>
            <Badge>{t("ai.source.rule")} · {job.stages.rule ?? 0}</Badge>
            <Badge tone="accent">{t("ai.source.neighbour")} · {job.stages.neighbour ?? 0}</Badge>
            <Badge tone="violet">{t("ai.source.ai")} · {job.stages.ai ?? 0}</Badge>
            {(job.tokens_in + job.tokens_out) > 0 && <TokenChip usage={{ input: job.tokens_in, output: job.tokens_out }} saved={job.tokens_saved} />}
          </div>
        </>
      );
    }
    if (step === "apply" && apply) {
      return (
        <>
          <ProgressBar value={apply.done ?? 0} max={apply.total || 1} />
          <div className="mt-1.5 flex flex-wrap gap-3 text-2xs">
            <span className="text-fg-3">{apply.dry_run ? t("agents.tracker.dryRun", { n: apply.total ?? 0 }) : t("agents.tracker.applyProgress", { done: apply.done ?? 0, total: apply.total ?? 0 })}</span>
            <span className="text-ok">{t("agents.applied", { n: apply.applied ?? 0 })}</span>
            {(apply.failed ?? 0) > 0 && <span className="text-bad">{t("agents.failed", { n: apply.failed ?? 0 })}</span>}
            {(apply.held ?? 0) > 0 && !apply.held_by && <span className="text-warn">{t("agents.tracker.held", { n: apply.held ?? 0, pct: Math.round((p?.min_confidence ?? 0.9) * 100) })}</span>}
          </div>
          {apply.held_by && Object.keys(apply.held_by).length > 0 && (
            <div className="mt-2 rounded-lg border border-warn/25 bg-warn/5 p-2.5 text-2xs">
              <div className="mb-1 font-medium text-warn">{t("agents.tracker.heldTitle", { n: apply.held ?? 0 })}</div>
              <ul className="space-y-0.5 text-fg-2">
                {Object.entries(apply.held_by).sort((a, b) => (b[1] ?? 0) - (a[1] ?? 0)).map(([r, n]) => (
                  <li key={r}>• {t(`agents.tracker.heldBy.${r}` as TKey, { n: n ?? 0, pct: Math.round((p?.min_confidence ?? 0.9) * 100) })}</li>
                ))}
              </ul>
            </div>
          )}
          {accessDeniedTrips(apply.access_denied).map((a, i) => (
            <p key={a.account ?? i} className="mt-2 rounded-lg border border-bad/25 bg-bad/5 p-2.5 text-2xs text-bad">
              {t("agents.tracker.accessDenied", { account: a.account ?? "?", denied: a.denied, attempted: a.attempted, pct: guardsOf(apply.guards).apply_denied_max_rate_pct, min: guardsOf(apply.guards).apply_denied_min_attempts })}
            </p>
          ))}
          {!!apply.failed_by?.length && (
            <div className="mt-2 rounded-lg border border-bad/25 bg-bad/5 p-2.5 text-2xs">
              <div className="mb-1 font-medium text-bad">{t("agents.tracker.failedTitle", { n: apply.failed ?? 0 })}</div>
              <ul className="space-y-1">
                {apply.failed_by.map((f) => (
                  <li key={`${f.cause}-${f.action}-${f.resource_type}`}>
                    <details className="group">
                      <summary className="cursor-pointer list-none text-fg-2 hover:text-fg">
                        <span className="mr-1 inline-block transition group-open:rotate-90">▸</span>
                        <span className="font-mono">{f.count} × {f.resource_type}</span> —{" "}
                        {f.cause === "AccessDenied" && f.resource_policy ? t("agents.tracker.failResourcePolicy")
                          : f.cause === "AccessDenied" && f.action ? t("agents.tracker.failMissingAction", { action: f.action })
                            : t(`agents.tracker.failCause.${f.cause}` as TKey)}
                        {f.handled?.removed ? <span className="ml-1 text-ok">· {t("agents.tracker.handledRemoved", { n: f.handled.removed })}</span> : null}
                        {f.handled?.waived ? <span className="ml-1 text-ok">· {t("agents.tracker.handledWaived", { n: f.handled.waived })}</span> : null}
                      </summary>
                      <ul className="ml-4 mt-1 max-h-60 space-y-1.5 overflow-y-auto border-l border-bad/20 pl-2">
                        {(f.items ?? []).map((it) => (
                          <li key={it.proposal_id}>
                            {it.resource_id ? (
                              <Link to={`/app/inventory?resource=${it.resource_id}`} className="font-medium text-fg hover:text-accent">{it.name || it.arn}</Link>
                            ) : <span className="font-medium">{it.name || it.arn}</span>}
                            <div className="break-all font-mono text-fg-3">{it.arn}</div>
                            <div className="break-words font-mono text-bad/90">{it.error}</div>
                          </li>
                        ))}
                        {!f.items?.length && f.sample && <li className="break-words font-mono text-bad/90">{f.sample}</li>}
                      </ul>
                    </details>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      );
    }
    if (step === "report" && run.summary) return <p className="text-xs text-fg-2">{run.summary}</p>;
    return null;
  };

  const stepsShown = RUN_STEPS.filter((s) => (s !== "apply" || p?.mode === "autopilot") && (s !== "propose" || p?.mode !== "observe"));
  const pct = (() => {
    if (!run) return 0;
    if (!running) return 100;
    const phase = run.progress?.phase;
    if (phase === "propose" && job?.total) return 20 + (60 * job.processed) / job.total;
    if (phase === "apply" && apply?.total) return 80 + (15 * (apply.done ?? 0)) / apply.total;
    if (phase === "scan" && scan?.total) return (20 * (scan.done ?? 0)) / scan.total;
    return { scan: 5, analyse: 20, propose: 20, apply: 80, report: 95 }[phase ?? "scan"];
  })();

  return (
    <Drawer open onClose={onClose} width="max-w-2xl" title={agentName}
      subtitle={run ? `${fmtDate(run.started_at, locale)} · ${run.triggered_by ?? run.trigger}` : t("common.loading")}>
      {!run ? <LoadingBlock rows={6} /> : (
        <div className="space-y-6">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={runTone(run.status)} dot>{t(`runStatus.${run.status}` as TKey)}</Badge>
              <span className="font-mono text-xs text-fg-3">{duration(run.started_at, run.finished_at)}</span>
              {p?.mode && <Badge tone="accent">{t(`agents.mode.${p.mode}` as TKey)}</Badge>}
              <Badge>{p?.target_keys?.length ? p.target_keys.join(", ") : t("agents.launch.allTags")}</Badge>
              {p?.mode === "autopilot" && <Badge tone="violet">≥ {fmtPct((p.min_confidence ?? 0) * 100, locale)}</Badge>}
              {p?.dry_run && <Badge tone="warn">dry-run</Badge>}
            </div>
            <div className="mt-4 h-2 overflow-hidden rounded-full bg-line">
              <div className={cn("h-full rounded-full transition-all duration-700",
                run.status === "failed" ? "bg-bad" : "bg-gradient-to-r from-[rgb(var(--accent))] to-[rgb(var(--accent-2))]",
                running && "animate-pulse")} style={{ width: `${pct}%` }} />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Kpi label={t("agents.tracker.kpiFindings")} value={fmtNumber(run.progress?.analyse?.findings ?? run.findings, locale)} />
            <Kpi label={t("agents.tracker.kpiAnalysed")} value={job ? `${fmtNumber(job.processed, locale)}` : "—"} sub={job ? `/ ${fmtNumber(job.total, locale)}` : undefined} tone="accent" />
            <Kpi label={t("agents.tracker.kpiProposals")} value={fmtNumber(job?.proposals_created ?? run.proposals_created, locale)} tone="violet" />
            <Kpi label={t("agents.tracker.kpiApplied")} value={fmtNumber(apply?.applied ?? run.auto_applied, locale)} tone="ok"
              sub={(apply?.failed ?? run.failed) ? t("agents.failed", { n: apply?.failed ?? run.failed }) : undefined} />
          </div>

          <ol className="relative space-y-4 border-l border-line pl-6">
            {stepsShown.map((s) => {
              const st = stepState(run, s);
              const Icon = st === "done" ? CheckCircle2 : st === "failed" ? XCircle : st === "skipped" ? CircleSlash : st === "running" ? Loader2 : Circle;
              const msg = [...run.steps].reverse().find((x) => x.step === s)?.message;
              const body = stepBody(s);
              return (
                <li key={s} className="relative">
                  <span className={cn("absolute -left-[33px] top-0 flex h-5 w-5 items-center justify-center rounded-full bg-panel",
                    { done: "text-ok", failed: "text-bad", skipped: "text-fg-3", running: "text-accent", partial: "text-warn", pending: "text-fg-3" }[st])}>
                    <Icon className={cn("h-4 w-4", st === "running" && "animate-spin")} />
                  </span>
                  <div className="flex items-center gap-2">
                    <span className={cn("text-sm font-medium", st === "pending" && "text-fg-3")}>{t(`agents.step.${s}` as TKey)}</span>
                    <span className="text-2xs text-fg-3">{t(`agents.tracker.state.${st}` as TKey)}</span>
                  </div>
                  {body ? <div className="mt-2">{body}</div> : msg && <p className="mt-0.5 text-2xs text-fg-3">{msg}</p>}
                </li>
              );
            })}
          </ol>

          {!!run.progress?.analyse?.skills?.length && (
            <section className="rounded-xl border border-line p-3">
              <h4 className="mb-2 flex items-center gap-1.5 text-xs font-semibold"><BookOpenCheck className="h-3.5 w-3.5 text-info" />{t("agents.skills.runTitle")}</h4>
              <ul className="space-y-1.5">
                {run.progress.analyse.skills.map((s) => (
                  <li key={s.skill_id} className="flex flex-wrap items-baseline justify-between gap-2 text-xs">
                    <span className="font-medium">{s.name}</span>
                    <span className={cn("text-2xs", s.violated ? "text-warn" : "text-fg-3")}>
                      {t("agents.skills.runLine", { violated: s.violated, fixable: s.fixable, matched: s.matched })}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {run.status === "failed" && run.steps.at(-1) && <p className="rounded-lg bg-bad/10 p-3 text-xs text-bad">{run.steps.at(-1)?.message}</p>}

          {job && (
            <div className="flex flex-wrap gap-2 border-t border-line pt-4 text-xs">
              <Link to={`/app/remediation?job=${job.id}`} className="inline-flex items-center gap-1 rounded-lg border border-line px-3 py-1.5 hover:border-accent/40">
                <ExternalLink className="h-3.5 w-3.5" /> {t("agents.tracker.seeProposals")}
              </Link>
              {(apply?.applied ?? 0) > 0 && (
                <Link to={`/app/remediation?job=${job.id}&status=applied`} className="inline-flex items-center gap-1 rounded-lg border border-line px-3 py-1.5 hover:border-accent/40">
                  <ExternalLink className="h-3.5 w-3.5" /> {t("agents.tracker.seeApplied")}
                </Link>
              )}
            </div>
          )}
        </div>
      )}
    </Drawer>
  );
}
