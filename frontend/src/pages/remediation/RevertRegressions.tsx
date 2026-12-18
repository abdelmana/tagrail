import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, History, ShieldCheck, TriangleAlert, Users } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { ConfirmButton } from "../../components/ui/Layout";
import { Modal } from "../../components/ui/Modal";
import { ErrorState, LoadingBlock } from "../../components/ui/States";
import { useI18n, type TKey } from "../../i18n";
import { api, type RestoreState, type RevertInfo, type RevertItem, type RevertStatus } from "../../lib/api";
import { cn } from "../../lib/cn";
import { fmtNumber, fmtRelative } from "../../lib/format";
import { errMsg, useToast } from "../../lib/toast-context";
import { ApplyTracker } from "./ApplyAll";

const SELECTABLE: RevertStatus[] = ["ok", "invalid_before"];
const TONE: Record<RevertStatus, "ok" | "warn" | "neutral" | "bad"> = {
  ok: "ok", invalid_before: "warn", conflict: "warn", superseded: "neutral", deleted: "neutral", waived: "neutral", no_change: "neutral",
};

const STATE_TONE: Record<RestoreState, "ok" | "warn" | "bad" | "info" | "neutral"> = {
  pending: "info", restored: "ok", conflict: "warn", failed: "bad", rolled_back: "neutral",
};

/** Lists: outcome of the latest restore, else why the regression cannot be restored (nothing when it can). */
export function RestoreBadge({ info }: { info: Partial<RevertInfo> }) {
  const { t } = useI18n();
  if (info.restore) {
    const s = info.restore.state;
    return <span title={t(`remediation.revert.stateHint.${s}` as TKey)}><Badge tone={STATE_TONE[s]}>{t(`remediation.revert.state.${s}` as TKey)}</Badge></span>;
  }
  if (info.revertable !== false || !info.revert_status) return null;
  return (
    <span title={t(`remediation.revert.why.${info.revert_status}` as TKey)}>
      <Badge tone="neutral">{t(`remediation.revert.status.${info.revert_status}` as TKey)}</Badge>
    </span>
  );
}

/** Restore the tags removed or changed by regressions: server-side preview, then proposals (four-eyes) or a job on AWS. */
export function RevertModal({ eventIds, onClose, onDone }: { eventIds: string[]; onClose: () => void; onDone?: () => void }) {
  const { t, locale } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [job, setJob] = useState<string | null>(null);
  // The Regressions and Compare lists show each line's restore outcome ("Restored" / "Conflict").
  const refreshLists = () => {
    qc.invalidateQueries({ queryKey: ["regressions"] });
    qc.invalidateQueries({ queryKey: ["scans", "compare", "items"] });
  };
  const preview = useQuery({ queryKey: ["revert-preview", eventIds], queryFn: () => api.remediation.revertPreview(eventIds) });
  const [touched, setPicked] = useState<Set<string> | null>(null);
  const p = preview.data;
  // Restorable lines are selected by default; an old value that violates today's taxonomy must be opted in.
  const picked = touched ?? new Set(p?.items.filter((i) => i.status === "ok").map((i) => i.event_id));
  const sel = [...picked];
  const direct = !!p && p.can_apply && !p.needs_approval;
  const run = useMutation({
    mutationFn: (apply: boolean) => api.remediation.revert(sel, apply, p?.items.some((i) => i.status === "invalid_before" && picked.has(i.event_id))),
    onSuccess: (r) => {
      refreshLists();
      qc.invalidateQueries({ queryKey: ["proposals"] });
      qc.invalidateQueries({ queryKey: ["remediation-stats"] });
      onDone?.();
      if (r.job) {
        setJob(r.job.id);
        return;
      }
      toast.push(t("remediation.revert.created", { n: r.proposals.length }), "ok",
        { label: t("remediation.revert.open"), onClick: () => navigate("/app/remediation?status=pending&source=regression_revert") });
      onClose();
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  if (job) {
    return <ApplyTracker jobId={job} onClose={onClose} onFinished={refreshLists} onShowStatus={(s) => navigate(`/app/remediation?status=${s}&source=regression_revert`)} />;
  }
  const toggle = (id: string) => setPicked(() => {
    const next = new Set(picked);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return next;
  });
  const n = fmtNumber(sel.length, locale);
  return (
    <Modal open onClose={onClose} size="lg" title={t("remediation.revert.title")} subtitle={t("remediation.revert.hint")}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          {direct && (
            <Button variant="secondary" disabled={!sel.length} loading={run.isPending && run.variables === false} onClick={() => run.mutate(false)}>
              {t("remediation.revert.proposeOnly", { n })}
            </Button>
          )}
          {direct ? (
            <ConfirmButton variant="primary" icon={<History className="h-4 w-4" />} disabled={!sel.length}
              title={t("remediation.revert.confirmTitle", { n })} message={t("remediation.revert.confirmText")}
              confirmLabel={t("remediation.revert.applyNow", { n })} onConfirm={() => run.mutateAsync(true)}>
              {t("remediation.revert.applyNow", { n })}
            </ConfirmButton>
          ) : (
            <Button variant="primary" icon={<History className="h-4 w-4" />} disabled={!sel.length} loading={run.isPending} onClick={() => run.mutate(false)}>
              {t("remediation.revert.proposeOnly", { n })}
            </Button>
          )}
        </>
      }>
      {preview.isError ? <ErrorState error={preview.error} /> : !p ? <LoadingBlock rows={4} /> : (
        <div className="space-y-4">
          {p.needs_approval && (
            <p className="flex items-start gap-2 rounded-lg border border-info/30 bg-info/5 p-3 text-xs text-fg-2">
              <Users className="mt-0.5 h-3.5 w-3.5 shrink-0 text-info" />{t("remediation.revert.fourEyes")}
            </p>
          )}
          {p.will_apply === 0 && <p className="text-sm text-warn">{t("remediation.revert.none")}</p>}
          <ul className="divide-y divide-line rounded-xl border border-line">
            {p.items.map((it) => <RevertRow key={it.event_id} it={it} checked={picked.has(it.event_id)} onToggle={() => toggle(it.event_id)} />)}
          </ul>
          <p className="flex items-center gap-1.5 text-2xs text-fg-3"><ShieldCheck className="h-3.5 w-3.5 text-ok" />{t("remediation.revert.safe")}</p>
        </div>
      )}
    </Modal>
  );
}

function RevertRow({ it, checked, onToggle }: { it: RevertItem; checked: boolean; onToggle: () => void }) {
  const { t, locale } = useI18n();
  const selectable = SELECTABLE.includes(it.status);
  return (
    <li className={cn("flex items-start gap-3 px-3 py-2.5", !selectable && "opacity-70")}>
      <input type="checkbox" className="mt-1 accent-[rgb(var(--accent))]" checked={checked} disabled={!selectable} onChange={onToggle}
        aria-label={t("remediation.revert.select", { name: it.resource.name })} />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <Link to={`/app/inventory?resource=${it.resource.id}`} className="truncate text-sm font-medium hover:text-accent">{it.resource.name}</Link>
          <Badge tone={TONE[it.status]}>{it.status === "invalid_before" && <TriangleAlert className="h-3 w-3" />}{t(`remediation.revert.status.${it.status}` as TKey)}</Badge>
        </div>
        <div className="truncate font-mono text-2xs text-fg-3">{it.resource.resource_type} · {it.resource.account_name} · {it.resource.region}</div>
        {!selectable && <div className="mt-0.5 text-2xs text-fg-3">{t(`remediation.revert.why.${it.status}` as TKey)}</div>}
        {it.changes.length > 0 && (
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {it.changes.map((c) => (
              <span key={c.key} className="inline-flex items-center gap-1 rounded bg-panel-2 px-1.5 py-0.5 font-mono text-2xs">
                {c.key}: <span className={cn("text-fg-3", c.current !== c.from && "text-warn")}>{c.current ?? t("scanCenter.empty")}</span>
                <ArrowRight className="h-3 w-3 text-fg-3" />
                <span className={c.valid ? "text-ok" : "text-warn"}>{c.to}</span>
              </span>
            ))}
          </div>
        )}
      </div>
      <div className="shrink-0 text-right text-2xs text-fg-3">
        {it.at && <div>{fmtRelative(it.at, locale)}</div>}
        <div className="max-w-[12rem] truncate" title={it.actor ?? undefined}>{it.actor ? t("scanCenter.by", { actor: it.actor }) : t("command.unattributed")}{it.tool ? ` (${it.tool})` : ""}</div>
      </div>
    </li>
  );
}

/** Sticky action bar for a multi-selection of regressions. */
export function RevertBar({ count, onRevert, onClear }: { count: number; onRevert: () => void; onClear: () => void }) {
  const { t, locale } = useI18n();
  if (!count) return null;
  return (
    <div className="sticky bottom-3 z-10 mx-auto mt-3 flex w-fit items-center gap-3 rounded-xl border border-accent/30 bg-panel px-4 py-2 shadow-lg">
      <span className="text-sm">{t("remediation.revert.selected", { n: fmtNumber(count, locale) })}</span>
      <Button size="sm" variant="ghost" onClick={onClear}>{t("remediation.revert.clear")}</Button>
      <Button size="sm" variant="primary" icon={<History className="h-4 w-4" />} onClick={onRevert}>
        {t("remediation.revert.restoreN", { n: fmtNumber(count, locale) })}
      </Button>
    </div>
  );
}
