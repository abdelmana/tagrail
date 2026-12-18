import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, CircleSlash, Play, ShieldCheck, TriangleAlert, XCircle } from "lucide-react";
import { useEffect } from "react";
import { Link } from "react-router-dom";
import { ProgressRing } from "../../components/scan/ScanCenter";
import { fmtDuration } from "../../components/scan/useScanCenter";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { ConfirmButton } from "../../components/ui/Layout";
import { Drawer, Modal } from "../../components/ui/Modal";
import { ErrorState, LoadingBlock } from "../../components/ui/States";
import { useI18n, type TKey } from "../../i18n";
import { accessDeniedTrips, api, guardsOf, type ApplyLive, type RemediationFilters } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { fmtNumber } from "../../lib/format";
import { errMsg, useToast } from "../../lib/toast-context";

type Body = RemediationFilters & { status: "pending" | "approved" };

export function ApplyAllModal({ body, chips, onClose, onStarted }: {
  body: Body; chips: string[]; onClose: () => void; onStarted: (jobId: string) => void;
}) {
  const { t, locale } = useI18n();
  const toast = useToast();
  const preview = useQuery({ queryKey: ["apply-all-preview", body], queryFn: () => api.remediation.applyAllPreview(body) });
  const start = useMutation({
    mutationFn: () => api.remediation.applyAll(body),
    onSuccess: (r) => onStarted(r.job.id),
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const p = preview.data;
  const max = Math.max(1, ...(p?.by_account.map((a) => a.count) ?? [1]));
  return (
    <Modal open onClose={onClose} size="lg" title={t("remediation.applyAllTitle")} subtitle={t("remediation.applyAllHint")}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" icon={<Play className="h-4 w-4" />} loading={start.isPending} disabled={!p?.total} onClick={() => start.mutate()}>
            {t("remediation.applyAllStart")}
          </Button>
        </>
      }>
      {preview.isError ? <ErrorState error={preview.error} /> : !p ? <LoadingBlock rows={3} /> : p.total === 0 ? (
        <p className="py-6 text-center text-sm text-fg-3">{t("remediation.applyAllNone")}</p>
      ) : (
        <div className="space-y-5">
          <div className="flex items-center gap-4 rounded-xl border border-accent/30 bg-accent/5 p-4">
            <div className="font-display text-4xl font-semibold tabular-nums text-accent">{fmtNumber(p.will_apply, locale)}</div>
            <div className="text-sm">
              <div className="font-medium">{t("remediation.applyAllCount", { n: fmtNumber(p.will_apply, locale) })}</div>
              <div className="mt-0.5 text-xs text-fg-3">
                {p.min_confidence ? t("remediation.applyAllThreshold", { n: Math.round(p.min_confidence * 100) }) : t("remediation.applyAllNoThreshold")}
              </div>
            </div>
          </div>
          {p.total > p.will_apply && <p className="text-xs text-warn">{t("remediation.applyAllLimit", { n: fmtNumber(p.limit, locale) })}</p>}
          {p.low_confidence > 0 && (
            <p className="flex items-center gap-1.5 text-xs text-warn"><TriangleAlert className="h-3.5 w-3.5" />{t("remediation.applyAllLow", { n: p.low_confidence })}</p>
          )}
          {p.status === "pending" && <p className="text-xs text-fg-2">{t("remediation.applyAllApprove")}</p>}
          {chips.length > 0 && (
            <div>
              <div className="label mb-1.5">{t("remediation.applyAllScope")}</div>
              <div className="flex flex-wrap gap-1.5">{chips.map((c) => <Badge key={c} tone="accent">{c}</Badge>)}</div>
            </div>
          )}
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <div className="label mb-1.5">{t("remediation.tracker.byAccount")}</div>
              <ul className="space-y-1.5">
                {p.by_account.map((a) => (
                  <li key={a.account_id} className="text-xs">
                    <div className="flex justify-between"><span>{a.name}</span><span className="font-mono text-fg-3">{fmtNumber(a.count, locale)}</span></div>
                    <div className="mt-0.5 h-1.5 overflow-hidden rounded-full bg-panel-2">
                      <div className="h-full rounded-full bg-gradient-to-r from-[rgb(var(--accent))] to-[rgb(var(--accent-2))]" style={{ width: `${(100 * a.count) / max}%` }} />
                    </div>
                  </li>
                ))}
              </ul>
            </div>
            <div>
              <div className="label mb-1.5">{t("remediation.bySource")}</div>
              <div className="flex flex-wrap gap-1.5">
                {Object.entries(p.by_source).map(([s, n]) => <Badge key={s}>{t(`ai.source.${s}` as TKey)} · {fmtNumber(n, locale)}</Badge>)}
              </div>
            </div>
          </div>
          <p className="flex items-center gap-1.5 text-2xs text-fg-3"><ShieldCheck className="h-3.5 w-3.5 text-ok" />{t("remediation.applyAllSafe")}</p>
        </div>
      )}
    </Modal>
  );
}

function causeText(t: ReturnType<typeof useI18n>["t"], c: { cause: string; action?: string | null; resource_policy?: boolean }): string {
  if (c.cause === "AccessDenied" && c.resource_policy) return t("agents.tracker.failResourcePolicy");
  if (c.cause === "AccessDenied" && c.action) return t("agents.tracker.failMissingAction", { action: c.action });
  return t(`agents.tracker.failCause.${c.cause}` as TKey);
}

/** Live follow-up of an apply job, or of a mass rollback (kind "rollback": `applied` counts the rolled-back proposals). */
export function ApplyTracker({ jobId, onClose, onShowStatus, onFinished }: {
  jobId: string; onClose: () => void; onShowStatus?: (s: "applied" | "failed") => void; onFinished?: () => void;
}) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const q = useQuery({
    queryKey: ["job", jobId],
    queryFn: () => api.remediation.job(jobId),
    refetchInterval: (s) => (!s.state.data || s.state.data.status === "running" ? 1000 : false),
    meta: { silent: true },
  });
  const cancel = useMutation({ mutationFn: () => api.remediation.cancelJob(jobId), onError: (e) => toast.push(errMsg(e), "bad") });
  const qc = useQueryClient();
  const j = q.data;
  const live = (j?.result ?? {}) as Partial<ApplyLive>;
  const total = live.total ?? j?.total ?? 0;
  const done = live.done ?? j?.progress ?? 0;
  const running = j?.status === "running";
  // Keep the tab counters and the menu badge in step with the application (every ~25 items and at the end).
  const step = running ? Math.floor(done / 25) : -1;
  useEffect(() => {
    qc.invalidateQueries({ queryKey: ["remediation-stats"] });
    if (step === -1) {
      qc.invalidateQueries({ queryKey: ["proposals"] });
      onFinished?.();
    }
  }, [step, qc]);  // eslint-disable-line react-hooks/exhaustive-deps -- onFinished: once per step, not per render
  const pct = total ? (100 * done) / total : running ? 0 : 100;
  const rb = j?.kind === "rollback";
  const tk = (k: "running" | "failedJob" | "cancelled" | "done" | "applied" | "cancelText"): TKey =>
    rb ? `campaigns.tracker.${k}` : `remediation.tracker.${k}`;
  const title = !j ? "" : running ? t(tk("running")) : j.status === "failed" ? t(tk("failedJob"))
    : live.cancelled ? t(tk("cancelled")) : t(tk("done"));
  const accounts = Object.values(live.accounts ?? {});

  return (
    <Drawer open onClose={onClose} width="max-w-3xl" title={title}
      actions={running && can("remediation:apply") ? (
        j?.cancelling || cancel.isSuccess ? <Badge tone="warn">{t("remediation.tracker.cancelling")}</Badge> : (
          <ConfirmButton size="sm" variant="danger" icon={<CircleSlash className="h-4 w-4" />} title={t("remediation.tracker.cancelTitle")}
            message={t(tk("cancelText"))} onConfirm={() => cancel.mutateAsync()}>
            {t("remediation.tracker.cancel")}
          </ConfirmButton>
        )
      ) : undefined}>
      {!j ? <LoadingBlock rows={4} /> : (
        <div className="space-y-5">
          <section className="ring-gradient flex flex-col items-center gap-5 rounded-2xl bg-panel-2/30 p-5 sm:flex-row">
            <ProgressRing value={pct} size={132}>
              <div className="font-display text-3xl font-semibold">{Math.floor(pct)}<span className="text-base text-fg-3">%</span></div>
              <div className="font-mono text-2xs text-fg-3">{fmtNumber(done, locale)}/{fmtNumber(total, locale)}</div>
            </ProgressRing>
            <div className="grid flex-1 grid-cols-2 gap-2 sm:grid-cols-4">
              {([
                ["applied", live.applied ?? 0, "text-ok"], ["failed", live.failed ?? 0, (live.failed ?? 0) ? "text-bad" : ""],
                ["skipped", live.skipped ?? 0, "text-fg-3"], ["remaining", Math.max(0, total - done), "text-accent"],
              ] as const).map(([k, v, tone]) => (
                <div key={k} className="rounded-xl border border-line bg-panel/60 p-3 text-center">
                  <div className={cn("font-display text-2xl font-semibold tabular-nums", tone)}>{fmtNumber(v, locale)}</div>
                  <div className="text-2xs text-fg-3">{t(k === "applied" ? tk("applied") : `remediation.tracker.${k}` as TKey)}</div>
                </div>
              ))}
              <div className="col-span-2 flex flex-wrap gap-x-4 text-2xs text-fg-3 sm:col-span-4">
                {!!live.rate_per_min && <span>{t("remediation.tracker.rate", { n: fmtNumber(live.rate_per_min, locale, 1) })}</span>}
                {running && live.eta_s !== null && live.eta_s !== undefined && <span>{t("remediation.tracker.eta", { t: fmtDuration(live.eta_s) })}</span>}
                {rb && live.guards?.workers !== undefined && (
                  <span>{t(live.guards.sqlite_capped ? "campaigns.tracker.workersSqlite" : "campaigns.tracker.workers", { n: live.guards.workers, max: live.guards.max_parallel ?? live.guards.workers })}</span>
                )}
              </div>
            </div>
          </section>

          {(live.aborted ?? []).map((a) => (
            <p key={a.account} className="rounded-lg border border-bad/30 bg-bad/10 p-3 text-xs text-bad">
              {t("remediation.tracker.aborted", { account: a.account, n: guardsOf(live.guards).apply_max_connection_errors })}<span className="mt-1 block font-mono text-2xs opacity-80">{a.error}</span>
            </p>
          ))}
          {accessDeniedTrips(live.access_denied).map((a, i) => (
            <p key={a.account ?? i} className="rounded-lg border border-bad/30 bg-bad/10 p-3 text-xs text-bad">
              {t("remediation.tracker.accessDenied", { account: a.account ?? "?", denied: a.denied, attempted: a.attempted, pct: guardsOf(live.guards).apply_denied_max_rate_pct, min: guardsOf(live.guards).apply_denied_min_attempts })}
              {a.error && <span className="mt-1 block font-mono text-2xs opacity-80">{a.error}</span>}
            </p>
          ))}
          {(live.read_only ?? []).map((a) => (
            <p key={a} className="rounded-lg border border-warn/30 bg-warn/10 p-3 text-xs text-warn">{t("remediation.tracker.readOnly", { account: a })}</p>
          ))}
          {(live.unreachable ?? 0) > 0 && <p className="text-xs text-warn">{t("remediation.tracker.unreachable", { n: live.unreachable ?? 0 })}</p>}
          {!running && (live.skipped ?? 0) > 0 && <p className="text-xs text-fg-3">{t("remediation.tracker.skippedHint", { n: live.skipped ?? 0 })}</p>}
          {j.status === "failed" && <p className="rounded-lg bg-bad/10 p-3 text-xs text-bad">{j.message}</p>}

          {accounts.length > 0 && (
            <section className="rounded-xl border border-line p-4">
              <h4 className="mb-3 text-sm font-semibold">{t("remediation.tracker.byAccount")}</h4>
              <ul className="space-y-2.5">
                {accounts.map((a) => (
                  <li key={a.id} className="text-xs">
                    <div className="flex justify-between gap-2">
                      <span className="font-medium">{a.name}</span>
                      <span className="font-mono text-fg-3">
                        <span className="text-ok">{a.applied}</span>{a.failed ? <> · <span className="text-bad">{a.failed}</span></> : null} / {a.total}
                      </span>
                    </div>
                    <div className="mt-1 flex h-1.5 overflow-hidden rounded-full bg-panel-2">
                      <div className="bg-ok motion-safe:transition-[width]" style={{ width: `${(100 * a.applied) / Math.max(1, a.total)}%` }} />
                      <div className="bg-bad motion-safe:transition-[width]" style={{ width: `${(100 * a.failed) / Math.max(1, a.total)}%` }} />
                      <div className="bg-line-strong" style={{ width: `${(100 * a.skipped) / Math.max(1, a.total)}%` }} />
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {!!live.causes?.length && (
            <section className="rounded-xl border border-bad/25 bg-bad/5 p-4">
              <h4 className="mb-2 text-sm font-semibold text-bad">{t("remediation.tracker.causes")}</h4>
              <ul className="space-y-2 text-xs">
                {live.causes.map((c) => (
                  <li key={`${c.cause}-${c.action}`}>
                    <div className="flex flex-wrap items-baseline gap-x-2">
                      <span className="font-mono font-semibold">{c.count} ×</span>
                      <span className="text-fg">{causeText(t, c)}</span>
                      {c.handled > 0 && <span className="text-2xs text-ok">{t("remediation.tracker.handled", { n: c.handled })}</span>}
                    </div>
                    <div className="mt-0.5 font-mono text-2xs text-fg-3">{Object.entries(c.types).map(([ty, n]) => `${ty} (${n})`).join(" · ")}</div>
                    <div className="mt-0.5 break-words font-mono text-2xs text-bad/80" title={c.sample}>{c.sample}</div>
                  </li>
                ))}
              </ul>
            </section>
          )}

          <section className="rounded-xl border border-line">
            <h4 className="border-b border-line px-4 py-2.5 text-sm font-semibold">{t("remediation.tracker.feed")}</h4>
            {!live.recent?.length ? <p className="px-4 py-6 text-xs text-fg-3">{t("remediation.tracker.empty")}</p> : (
              <ol role="log" aria-live="polite" className="max-h-80 space-y-1.5 overflow-y-auto px-4 py-3">
                {live.recent.map((r, i) => (
                  <li key={`${r.resource_id}-${i}`} className="flex items-start gap-2 text-xs">
                    {r.status === "applied" ? <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ok" /> : <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-bad" />}
                    <div className="min-w-0 flex-1">
                      {r.resource_id ? <Link to={`/app/inventory?resource=${r.resource_id}`} className="font-medium hover:text-accent">{r.name}</Link> : <span className="font-medium">{r.name}</span>}
                      <span className="ml-1.5 text-2xs text-fg-3">{r.resource_type} · {r.account}</span>
                      {r.status === "failed" && <div className="break-words font-mono text-2xs text-bad/80">{causeText(t, { cause: r.cause ?? "Other", action: r.action })} — {r.error}</div>}
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </section>

          {!running && (
            <div className="flex flex-wrap gap-2">
              {onShowStatus && !rb && (live.applied ?? 0) > 0 && <Button size="sm" variant="secondary" onClick={() => onShowStatus("applied")}>{t("remediation.tracker.seeApplied")}</Button>}
              {onShowStatus && !rb && (live.failed ?? 0) > 0 && <Button size="sm" variant="secondary" onClick={() => onShowStatus("failed")}>{t("remediation.tracker.seeFailed")}</Button>}
              {!rb && (live.applied ?? 0) > 0 && <Link to={`/app/campaigns?job=${jobId}`}><Button size="sm" variant="ghost">{t("campaigns.seeCampaign")}</Button></Link>}
              <Button size="sm" variant="primary" className="ml-auto" onClick={onClose}>{t("common.close")}</Button>
            </div>
          )}
        </div>
      )}
    </Drawer>
  );
}
