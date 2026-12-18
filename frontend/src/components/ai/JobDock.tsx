import { CheckCircle2, ChevronDown, CircleSlash, Gauge, Loader2, Sparkles, TriangleAlert, X } from "lucide-react";
import { Link } from "react-router-dom";
import { useI18n, type TKey } from "../../i18n";
import type { AIJob } from "../../lib/api";
import { cn } from "../../lib/cn";
import { fmtCompact, fmtNumber, fmtRelative } from "../../lib/format";
import { Badge } from "../ui/Badge";
import { Button } from "../ui/Button";
import { ConfirmButton } from "../ui/Layout";
import { ProgressBar } from "../ui/States";

const STATUS_TONE = { running: "violet", success: "ok", cancelled: "neutral", budget: "warn", failed: "bad" } as const;

function logLine(e: AIJob["log"][number], t: (k: TKey, v?: Record<string, string | number>) => string): string {
  const v = Object.fromEntries(Object.entries(e).map(([k, x]) => [k, typeof x === "number" || typeof x === "string" ? x : ""]));
  return t(`ai.job.log.${e.kind}` as TKey, v);
}

/** Live AI analysis job: floating panel, collapsible into a pill that persists across screens. */
export function JobDock({ job, open, onOpen, onDismiss, onCancel }: {
  job: AIJob; open: boolean; onOpen: (o: boolean) => void; onDismiss: () => void; onCancel: () => Promise<unknown>;
}) {
  const { t, locale } = useI18n();
  const running = job.status === "running";
  const pct = job.total ? Math.round((100 * job.processed) / job.total) : 0;
  const used = job.tokens_in + job.tokens_out;
  const budgetPct = job.token_budget ? Math.min(100, Math.round((100 * used) / job.token_budget)) : 0;

  if (!open) {
    return (
      <button type="button" onClick={() => onOpen(true)}
        className="fixed bottom-5 right-5 z-40 flex items-center gap-2 rounded-full border border-accent-2/40 bg-panel/95 px-4 py-2 text-xs font-medium shadow-2xl backdrop-blur-xl hover:border-accent-2">
        {running ? <Loader2 className="h-4 w-4 animate-spin text-accent-2" /> : <Sparkles className="h-4 w-4 text-accent-2" />}
        {running ? t("ai.job.pill", { pct, done: fmtNumber(job.processed, locale), total: fmtNumber(job.total, locale) })
          : t(`ai.job.status.${job.status}` as TKey)}
      </button>
    );
  }

  return (
    <section aria-label={t("ai.job.title")}
      className="fixed bottom-5 right-5 z-40 w-[min(400px,calc(100vw-2rem))] rounded-2xl border border-accent-2/30 bg-panel/95 shadow-2xl backdrop-blur-xl animate-fade-up">
      <header className="flex items-center gap-2 border-b border-line px-4 py-3">
        <Sparkles className="h-4 w-4 text-accent-2" />
        <h3 className="flex-1 font-display text-sm font-semibold">{t("ai.job.title")}</h3>
        <Badge tone={STATUS_TONE[job.status]}>{t(`ai.job.status.${job.status}` as TKey)}</Badge>
        <button type="button" className="rounded p-1 text-fg-3 hover:text-fg" aria-label={t("ai.job.minimize")} onClick={() => onOpen(false)}>
          <ChevronDown className="h-4 w-4" />
        </button>
        {!running && (
          <button type="button" className="rounded p-1 text-fg-3 hover:text-fg" aria-label={t("common.close")} onClick={onDismiss}>
            <X className="h-4 w-4" />
          </button>
        )}
      </header>
      <div className="space-y-4 p-4 text-xs">
        <div>
          <div className="mb-1.5 flex justify-between text-fg-2">
            <span>{t("ai.job.progress", { done: fmtNumber(job.processed, locale), total: fmtNumber(job.total, locale) })}</span>
            <span className="text-fg-3">{fmtRelative(job.started_at, locale)}</span>
          </div>
          <ProgressBar value={job.processed} max={Math.max(1, job.total)} />
        </div>

        <div className="grid grid-cols-3 gap-2">
          {([["rule", job.stages.rule], ["neighbour", job.stages.neighbour], ["ai", job.stages.ai]] as const).map(([k, n]) => (
            <div key={k} className={cn("rounded-lg border p-2", k === "ai" ? "border-accent-2/30 bg-accent-2/5" : "border-line bg-panel-2/40")}>
              <div className="text-2xs text-fg-3">{t(`ai.source.${k}` as TKey)}</div>
              <div className="font-mono text-base font-semibold">{fmtNumber(n, locale)}</div>
              {k === "ai" && job.use_ai && (
                <div className="text-2xs text-fg-3">{t("ai.job.batches", { done: job.stages.ai_batches, total: job.stages.ai_batches_total })}</div>
              )}
            </div>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <span className="text-fg-2">{t("ai.job.suggestions", { n: fmtNumber(job.suggestions, locale) })}</span>
          <Badge tone="ok">{t("ai.job.high", { n: job.confidence.high ?? 0 })}</Badge>
          <Badge tone="warn">{t("ai.job.medium", { n: job.confidence.medium ?? 0 })}</Badge>
          <Badge tone="bad">{t("ai.job.low", { n: job.confidence.low ?? 0 })}</Badge>
        </div>

        {job.use_ai && (
          <div>
            <div className="mb-1 flex items-center justify-between text-fg-2">
              <span className="inline-flex items-center gap-1"><Gauge className="h-3.5 w-3.5" /> {t("ai.job.tokens", { used: fmtCompact(used, locale), budget: fmtCompact(job.token_budget, locale) })}</span>
              <span className="text-ok">{t("ai.saved", { n: fmtCompact(job.tokens_saved, locale) })}</span>
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-line">
              <div className={cn("h-full rounded-full", budgetPct >= 80 ? "bg-warn" : "bg-accent-2")} style={{ width: `${budgetPct}%` }} />
            </div>
          </div>
        )}

        {job.status === "budget" && (
          <p className="flex gap-1.5 rounded-lg bg-warn/10 p-2 text-warn"><TriangleAlert className="h-3.5 w-3.5 shrink-0" /> {t("ai.job.budgetReached", { n: job.ai_skipped })}</p>
        )}
        {job.status === "failed" && job.error && <p className="rounded-lg bg-bad/10 p-2 text-bad">{job.error}</p>}
        {job.status === "success" && (
          <p className="flex items-center gap-1.5 text-ok"><CheckCircle2 className="h-3.5 w-3.5" /> {t("ai.job.done", { n: job.proposals_created })}</p>
        )}
        {job.status === "cancelled" && <p className="flex items-center gap-1.5 text-fg-2"><CircleSlash className="h-3.5 w-3.5" /> {t("ai.job.cancelledText")}</p>}

        {job.log.length > 0 && (
          <ul className="max-h-28 space-y-0.5 overflow-y-auto rounded-lg bg-panel-2/50 p-2 font-mono text-2xs text-fg-3" aria-live="polite">
            {job.log.slice(-8).reverse().map((e, i) => <li key={i} className="truncate">{logLine(e, t)}</li>)}
          </ul>
        )}

        <div className="flex items-center justify-end gap-2">
          {running && (
            <ConfirmButton size="xs" variant="ghost" title={t("ai.job.cancel")} message={t("ai.job.cancelText")} onConfirm={onCancel}>
              {t("ai.job.cancel")}
            </ConfirmButton>
          )}
          {job.proposals_created > 0 && (
            <Link to={`/app/remediation?job=${job.id}&status=pending`} onClick={() => onOpen(false)}>
              <Button size="xs" variant="aiSoft">{t("ai.job.openProposals", { n: job.proposals_created })}</Button>
            </Link>
          )}
        </div>
      </div>
    </section>
  );
}
