import { useMutation, useQuery } from "@tanstack/react-query";
import { Eye, ShieldCheck, TriangleAlert, Undo2 } from "lucide-react";
import { useState } from "react";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Field, Input, Select } from "../../components/ui/Field";
import { Modal } from "../../components/ui/Modal";
import { ErrorState, LoadingBlock } from "../../components/ui/States";
import { Stepper } from "../../components/ui/Stepper";
import { useI18n, type TKey } from "../../i18n";
import { ApiError, api, EVIDENCE_LEVELS, type EvidenceLevel, type RollbackScope, type RollbackStatus } from "../../lib/api";
import { cn } from "../../lib/cn";
import { fmtDate, fmtNumber } from "../../lib/format";
import { errMsg, useToast } from "../../lib/toast-context";

const TONE: Record<RollbackStatus, "ok" | "warn" | "neutral"> = { ok: "ok", drift: "warn", read_only: "warn", deleted: "neutral" };
const SOURCES = ["rule", "neighbour", "ai", "hybrid", "manual", "skill", "regression_revert"] as const;
const TYPED_FROM = 10;

/** datetime-local value (local time) ↔ ISO string. */
const toLocal = (iso?: string) => {
  if (!iso) return "";
  const d = new Date(iso);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
};
const fromLocal = (v: string) => (v ? new Date(v).toISOString() : undefined);

/** Mass rollback: scope (filter only) → server preview → confirmation, typed from 10 proposals and always for a filter. */
export function RollbackModal({ scope: initial, label, onClose, onStarted }: {
  scope: RollbackScope; label?: string; onClose: () => void; onStarted: (jobId: string) => void;
}) {
  const { t, locale } = useI18n();
  const toast = useToast();
  const fixed = !!(initial.job_id || initial.agent_run_id);
  const [draft, setDraft] = useState<RollbackScope>(initial);
  const [scope, setScope] = useState<RollbackScope | null>(fixed ? initial : null);
  const [confirming, setConfirming] = useState(false);
  const [typed, setTyped] = useState("");
  const accounts = useQuery({ queryKey: ["accounts"], queryFn: api.accounts.list, enabled: !fixed });
  const preview = useQuery({
    queryKey: ["rollback-preview", scope], queryFn: () => api.remediation.rollbackPreview(scope!), enabled: !!scope,
  });
  const p = preview.data;
  const n = p?.will_rollback ?? 0;
  const needTyped = !fixed || n >= TYPED_FROM;
  const start = useMutation({
    mutationFn: () => api.remediation.rollbackMany(scope!, n, p!.token),
    onSuccess: (r) => onStarted(r.job.id),
    onError: (e) => {
      if (e instanceof ApiError && e.status === 409) {
        toast.push(t("campaigns.modal.conflict"), "info");
        setConfirming(false);
        setTyped("");
        preview.refetch();
      } else toast.push(errMsg(e), "bad");
    },
  });
  const step = !scope ? 0 : confirming ? 2 : 1;
  const set = (patch: Partial<RollbackScope>) => setDraft((d) => ({ ...d, ...patch }));
  const toggleLevel = (lv: EvidenceLevel) => {
    const cur = new Set(draft.evidence ?? []);
    if (cur.has(lv)) cur.delete(lv);
    else cur.add(lv);
    set({ evidence: EVIDENCE_LEVELS.filter((x) => cur.has(x)) });
  };

  const footer = (
    <>
      {step > 0 && !(fixed && step === 1) && (
        <Button variant="ghost" onClick={() => (confirming ? setConfirming(false) : setScope(null))}>{t("campaigns.modal.back")}</Button>
      )}
      <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
      {step === 0 && (
        <Button variant="primary" icon={<Eye className="h-4 w-4" />} disabled={!draft.applied_from} onClick={() => setScope({ ...draft })}>
          {t("campaigns.modal.previewBtn")}
        </Button>
      )}
      {step === 1 && n > 0 && <Button variant="primary" onClick={() => setConfirming(true)}>{t("campaigns.modal.next")}</Button>}
      {step === 2 && (
        <Button variant="danger" icon={<Undo2 className="h-4 w-4" />} loading={start.isPending}
          disabled={needTyped && typed.trim() !== String(n)} onClick={() => start.mutate()}>
          {t("campaigns.modal.button", { n: fmtNumber(n, locale) })}
        </Button>
      )}
    </>
  );

  return (
    <Modal open onClose={onClose} size="lg" title={t("campaigns.modal.title")} subtitle={label} footer={footer}>
      <div className="space-y-5">
        <Stepper current={step} steps={[t("campaigns.modal.steps.scope"), t("campaigns.modal.steps.preview"), t("campaigns.modal.steps.confirm")]} />

        {step === 0 && (
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label={t("campaigns.modal.from")}>
              <Input type="datetime-local" value={toLocal(draft.applied_from)} onChange={(e) => set({ applied_from: fromLocal(e.target.value) })} />
            </Field>
            <Field label={t("campaigns.modal.to")}>
              <Input type="datetime-local" value={toLocal(draft.applied_to)} onChange={(e) => set({ applied_to: fromLocal(e.target.value) })} />
            </Field>
            <Field label={t("campaigns.modal.appliedBy")}>
              <Input value={draft.applied_by ?? ""} maxLength={255} onChange={(e) => set({ applied_by: e.target.value })} />
            </Field>
            <Field label={t("campaigns.modal.account")}>
              <Select value={draft.account_id ?? ""} onChange={(e) => set({ account_id: e.target.value })}>
                <option value="">{t("campaigns.modal.anyAccount")}</option>
                {(accounts.data?.accounts ?? []).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
              </Select>
            </Field>
            <Field label={t("campaigns.modal.source")}>
              <Select value={draft.source ?? ""} onChange={(e) => set({ source: e.target.value })}>
                <option value="">{t("campaigns.modal.anySource")}</option>
                {SOURCES.map((s) => <option key={s} value={s}>{t(`ai.source.${s}` as TKey)}</option>)}
              </Select>
            </Field>
            <Field label={t("campaigns.modal.search")}>
              <Input value={draft.search ?? ""} maxLength={256} onChange={(e) => set({ search: e.target.value })} />
            </Field>
            <div className="sm:col-span-2">
              <div className="label mb-1.5">{t("campaigns.modal.evidence")}</div>
              <div className="flex flex-wrap gap-1.5">
                {EVIDENCE_LEVELS.map((lv) => {
                  const on = draft.evidence?.includes(lv);
                  return (
                    <button key={lv} type="button" aria-pressed={on} onClick={() => toggleLevel(lv)}
                      title={lv === "group" ? t("campaigns.groupRetired") : undefined}
                      className={cn("rounded-full border px-2.5 py-1 text-xs transition",
                        on ? "border-accent bg-accent/15 text-accent" : "border-line-strong text-fg-2 hover:border-accent/40",
                        lv === "group" && !on && "border-warn/40 text-warn")}>
                      {t(`campaigns.evidence.${lv}` as TKey)}
                    </button>
                  );
                })}
              </div>
            </div>
            {!draft.applied_from && <p className="text-xs text-fg-3 sm:col-span-2">{t("campaigns.modal.needPeriod")}</p>}
          </div>
        )}

        {step >= 1 && (preview.isLoading ? <LoadingBlock rows={4} /> : preview.isError ? (
          <ErrorState error={preview.error} onRetry={() => preview.refetch()} />
        ) : p && (
          <div className="space-y-4">
            <div className="rounded-xl border border-line bg-panel-2/40 p-4">
              <div className="font-medium">
                {n > 0 ? t("campaigns.modal.willRollback", { n: fmtNumber(n, locale) }) : t("campaigns.modal.nothing", {
                  drift: p.by_status.drift ?? 0, deleted: p.by_status.deleted ?? 0, read_only: p.by_status.read_only ?? 0,
                })}
              </div>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {(Object.entries(p.by_status) as [RollbackStatus, number][]).map(([s, c]) => (
                  <Badge key={s} tone={TONE[s]}>{t(`campaigns.rbStatus.${s}` as TKey)} · {fmtNumber(c, locale)}</Badge>
                ))}
              </div>
              {(p.by_status.ok ?? 0) > p.will_rollback && <p className="mt-2 text-xs text-warn">{t("campaigns.modal.limit", { n: fmtNumber(p.limit, locale) })}</p>}
            </div>
            <p className="flex items-start gap-1.5 text-xs text-fg-3"><ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ok" />{t("campaigns.modal.driftNote")}</p>

            {step === 1 && (
              <>
                <div className="grid gap-4 sm:grid-cols-2">
                  {p.by_account.length > 0 && (
                    <div>
                      <div className="label mb-1.5">{t("campaigns.modal.byAccount")}</div>
                      <ul className="space-y-1 text-xs">
                        {p.by_account.map((a) => (
                          <li key={a.account_id} className="flex justify-between gap-2"><span>{a.name}</span><span className="font-mono text-fg-3">{fmtNumber(a.count, locale)}</span></li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {Object.keys(p.by_evidence).length > 0 && (
                    <div>
                      <div className="label mb-1.5">{t("campaigns.modal.byEvidence")}</div>
                      <ul className="space-y-1 text-xs">
                        {(Object.entries(p.by_evidence) as [EvidenceLevel, number][]).map(([lv, c]) => (
                          <li key={lv} className="flex justify-between gap-2">
                            <span className={cn(lv === "group" && "text-warn")}>{t(`campaigns.evidence.${lv}` as TKey)}</span>
                            <span className="font-mono text-fg-3">{fmtNumber(c, locale)}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
                {p.sample.length > 0 && (
                  <div>
                    <div className="label mb-1.5">{t("campaigns.modal.sample")}</div>
                    <ul className="divide-y divide-line rounded-xl border border-line text-xs">
                      {p.sample.map((it) => (
                        <li key={it.proposal_id} className="px-3 py-2">
                          <div className="flex flex-wrap items-baseline justify-between gap-2">
                            <span className="min-w-0 truncate font-medium" title={it.resource.arn}>{it.resource.name || it.resource.arn}</span>
                            <span className="flex items-center gap-2 text-2xs text-fg-3">
                              {it.resource.account_name} · {fmtDate(it.applied_at, locale)}
                              <Badge tone={TONE[it.status]}>{t(`campaigns.rbStatus.${it.status}` as TKey)}</Badge>
                            </span>
                          </div>
                          <ul className="mt-1 space-y-0.5 font-mono text-2xs">
                            {it.changes.map((c) => (
                              <li key={c.key}>
                                <span className="text-fg-2">{c.key} : </span>
                                <span className="text-bad line-through" aria-label={t("campaigns.modal.current")}>− {c.current ?? t("campaigns.modal.absent")}</span>
                                <span className="mx-1 text-fg-3">→</span>
                                <span className="text-ok" aria-label={t("campaigns.modal.restored")}>+ {c.restore ?? t("campaigns.modal.absent")}</span>
                              </li>
                            ))}
                          </ul>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </>
            )}

            {step === 2 && (
              <div className="space-y-3">
                {needTyped && (
                  <Field label={t("campaigns.modal.type", { n: String(n) })}>
                    <Input inputMode="numeric" autoComplete="off" autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} />
                  </Field>
                )}
                <p className="flex items-center gap-1.5 text-2xs text-fg-3"><TriangleAlert className="h-3.5 w-3.5 text-warn" />{t("campaigns.modal.audited")}</p>
              </div>
            )}
          </div>
        ))}
      </div>
    </Modal>
  );
}
