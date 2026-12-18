import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, History, Undo2, Wand2 } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Badge, PulseDot } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card, StatCard } from "../components/ui/Card";
import { MiniBar } from "../components/ui/Charts";
import { Segmented, Toggle } from "../components/ui/Field";
import { PageHeader, Pagination, Th } from "../components/ui/Layout";
import { Drawer } from "../components/ui/Modal";
import { EmptyState, ErrorState, LoadingBlock } from "../components/ui/States";
import { useI18n, type TKey } from "../i18n";
import { api, type Campaign, type CampaignType, type RollbackScope } from "../lib/api";
import { useAuth } from "../lib/auth-context";
import { fmtDate, fmtNumber } from "../lib/format";
import { ApplyTracker } from "./remediation/ApplyAll";
import { RollbackModal } from "./campaigns/RollbackModal";

const PAGE = 50;
const STATUS_TONE: Record<string, "ok" | "warn" | "bad" | "info" | "neutral"> = {
  running: "info", success: "ok", failed: "bad", cancelled: "warn", partial: "warn",
};
const ICON: Record<CampaignType, typeof Wand2> = { job: Wand2, agent_run: Bot, rollback: Undo2 };

function label(t: ReturnType<typeof useI18n>["t"], c: Campaign) {
  return c.type === "agent_run" ? c.label : t(`campaigns.type.${c.type}` as TKey);
}

/** Apply jobs, rollbacks and agent runs that wrote tags, with mass rollback (previewed, typed confirmation, audited). */
export default function CampaignsPage() {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const [type, setType] = useState<"" | CampaignType>("");
  const [unlinked, setUnlinked] = useState(false);
  const [offset, setOffset] = useState(0);
  const [rollback, setRollback] = useState<{ scope: RollbackScope; label?: string } | null>(null);
  const [tracking, setTracking] = useState<string | null>(null);
  const q = useQuery({
    queryKey: ["campaigns"], queryFn: api.remediation.campaigns,
    refetchInterval: (s) => (s.state.data?.items.some((c) => c.status === "running") ? 5000 : false),
  });
  const all = q.data?.items ?? [];
  const rows = all.filter((c) => (!type || c.type === type) && (!unlinked || !c.linked));
  const openId = params.get("job") ?? params.get("run");
  const open = all.find((c) => c.id === openId) ?? null;
  const select = (c: Campaign | null) => setParams((p) => {
    const n = new URLSearchParams(p);
    n.delete("job");
    n.delete("run");
    if (c) n.set(c.type === "agent_run" ? "run" : "job", c.id);
    return n;
  });
  const sum = (k: "applied" | "rolled_back" | "failed") => rows.reduce((s, c) => s + (c.type === "rollback" && k === "rolled_back" ? 0 : c[k]), 0);
  const canApply = can("remediation:apply") && can("remediation:approve");
  const refresh = () => qc.invalidateQueries({ queryKey: ["campaigns"] });

  const rollbackOf = (c: Campaign) => {
    const date = fmtDate(c.started_at, locale);
    if (!c.linked) {
      setRollback({ scope: { applied_from: c.started_at ?? undefined, applied_to: c.finished_at ?? undefined, applied_by: c.actor ?? undefined } });
    } else if (c.type === "agent_run") {
      setRollback({ scope: { agent_run_id: c.id }, label: t("campaigns.modal.scopeRun", { name: c.label, date }) });
    } else {
      setRollback({ scope: { job_id: c.id }, label: t("campaigns.modal.scopeJob", { date, actor: c.actor ?? "" }) });
    }
  };

  return (
    <div>
      <PageHeader icon={<History />} title={t("campaigns.title")} subtitle={t("campaigns.subtitle")}
        actions={canApply && (
          <Button variant="primary" size="sm" icon={<Undo2 className="h-4 w-4" />} onClick={() => setRollback({ scope: {} })}>
            {t("campaigns.rollbackFilter")}
          </Button>
        )} />

      <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatCard label={t("campaigns.kpi.campaigns")} value={fmtNumber(rows.length, locale)} icon={<History className="h-4 w-4" />} />
        <StatCard label={t("campaigns.kpi.applied")} value={fmtNumber(sum("applied"), locale)} tone="ok" />
        <StatCard label={t("campaigns.kpi.rolledBack")} value={fmtNumber(sum("rolled_back"), locale)} tone="info" />
        <StatCard label={t("campaigns.kpi.failed")} value={fmtNumber(sum("failed"), locale)} tone="bad" />
      </div>

      <div className="mb-3 flex flex-wrap items-center gap-3">
        <Segmented size="sm" value={type} onChange={(v) => { setType(v); setOffset(0); }} options={[
          { value: "", label: t("campaigns.allTypes") }, { value: "job", label: t("campaigns.type.job") },
          { value: "agent_run", label: t("campaigns.type.agent_run") }, { value: "rollback", label: t("campaigns.type.rollback") },
        ]} />
        <Toggle checked={unlinked} onChange={(v) => { setUnlinked(v); setOffset(0); }} label={t("campaigns.unlinkedOnly")} />
      </div>

      <Card className="overflow-hidden">
        {q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : q.isPending ? <LoadingBlock rows={6} /> : all.length === 0 ? (
          <EmptyState icon={<History />} title={t("campaigns.empty.title")} description={t("campaigns.empty.text")}
            action={<Link to="/app/remediation"><Button variant="primary">{t("campaigns.empty.cta")}</Button></Link>} />
        ) : rows.length === 0 ? (
          <EmptyState title={t("campaigns.emptyFiltered")}
            action={<Button onClick={() => { setType(""); setUnlinked(false); }}>{t("campaigns.clearFilters")}</Button>} />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="border-b border-line bg-panel-2/40">
                  <tr>
                    <Th>{t("campaigns.col.campaign")}</Th><Th>{t("campaigns.col.actor")}</Th><Th>{t("campaigns.col.period")}</Th>
                    <Th>{t("campaigns.col.status")}</Th><Th className="text-right">{t("campaigns.col.applied")}</Th>
                    <Th className="text-right">{t("campaigns.col.rolledBack")}</Th><Th className="text-right">{t("campaigns.col.failed")}</Th><Th />
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {rows.slice(offset, offset + PAGE).map((c) => {
                    const Icon = ICON[c.type];
                    const kept = c.applied + c.rolled_back;
                    return (
                      <tr key={`${c.type}-${c.id}`} tabIndex={0} className="cursor-pointer transition hover:bg-panel-2/50 focus:bg-panel-2/50 focus:outline-none"
                        onClick={() => select(c)} onKeyDown={(e) => e.key === "Enter" && select(c)}>
                        <td className="px-4 py-2.5">
                          <span className="flex items-center gap-2">
                            <Icon className="h-4 w-4 shrink-0 text-fg-3" />
                            <span className="font-medium">{label(t, c)}</span>
                            {!c.linked && <span title={t("campaigns.unlinkedHint")}><Badge tone="warn">{t("campaigns.unlinked")}</Badge></span>}
                          </span>
                        </td>
                        <td className="px-4 py-2.5 text-xs text-fg-2">{c.actor}</td>
                        <td className="whitespace-nowrap px-4 py-2.5 text-xs text-fg-2">{fmtDate(c.started_at, locale)}</td>
                        <td className="px-4 py-2.5">
                          <span className="flex items-center gap-1.5">
                            {c.status === "running" && <PulseDot tone="accent" />}
                            <Badge tone={STATUS_TONE[c.status] ?? "neutral"}>{t(`campaigns.status.${c.status}` as TKey)}</Badge>
                          </span>
                        </td>
                        <td className="px-4 py-2.5 text-right font-mono text-ok">
                          {c.type === "rollback" ? "—" : fmtNumber(c.applied, locale)}
                          {kept > 0 && c.type !== "rollback" && <MiniBar value={c.applied / kept} className="ml-auto mt-1 w-16" />}
                        </td>
                        <td className="px-4 py-2.5 text-right font-mono text-fg-3">{fmtNumber(c.rolled_back, locale)}</td>
                        <td className="px-4 py-2.5 text-right font-mono text-bad">{c.failed ? fmtNumber(c.failed, locale) : ""}</td>
                        <td className="px-4 py-2.5 text-right" onClick={(e) => e.stopPropagation()}>
                          {canApply && c.type !== "rollback" && c.status !== "running" && (c.applied > 0 || !c.linked) && (
                            <Button size="xs" variant="ghost" icon={<Undo2 className="h-3.5 w-3.5" />} onClick={() => rollbackOf(c)}>
                              {c.linked ? t("campaigns.rollbackThis") : t("campaigns.rollbackFilter")}
                            </Button>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <Pagination offset={offset} limit={PAGE} total={rows.length} onChange={setOffset} />
          </>
        )}
      </Card>

      {open && !rollback && !tracking && (
        <Drawer open onClose={() => select(null)} width="max-w-xl" title={label(t, open)}
          subtitle={`${open.actor ?? ""} · ${fmtDate(open.started_at, locale)}${open.finished_at ? ` → ${fmtDate(open.finished_at, locale)}` : ""}`}>
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={STATUS_TONE[open.status] ?? "neutral"}>{t(`campaigns.status.${open.status}` as TKey)}</Badge>
              <Badge tone="neutral">{t(`campaigns.type.${open.type}` as TKey)}</Badge>
              {!open.linked && <Badge tone="warn">{t("campaigns.unlinked")}</Badge>}
            </div>
            {!open.linked && <p className="text-xs text-warn">{t("campaigns.unlinkedHint")}</p>}
            <div className="grid grid-cols-3 gap-2">
              {([["applied", open.applied, "text-ok"], ["rolledBack", open.rolled_back, "text-fg-2"], ["failed", open.failed, open.failed ? "text-bad" : ""]] as const).map(([k, v, tone]) => (
                <div key={k} className="rounded-xl border border-line bg-panel/60 p-3 text-center">
                  <div className={`font-display text-2xl font-semibold tabular-nums ${tone}`}>{fmtNumber(v, locale)}</div>
                  <div className="text-2xs text-fg-3">{t(`campaigns.col.${k}` as TKey)}</div>
                </div>
              ))}
            </div>
            {open.type === "rollback" && open.scope && (
              <div>
                <div className="label mb-1.5">{t("campaigns.detail.rollbackScope")}</div>
                <pre className="overflow-x-auto rounded-lg bg-panel-2/60 p-3 font-mono text-2xs text-fg-2">{JSON.stringify(open.scope.filters ?? open.scope, null, 2)}</pre>
              </div>
            )}
            <div className="flex flex-wrap gap-2">
              {open.type !== "agent_run" && (open.status === "running" || open.type === "rollback") && (
                <Button size="sm" onClick={() => setTracking(open.id)}>{t("campaigns.detail.follow")}</Button>
              )}
              {open.type === "agent_run" && (
                <Link to={`/app/agents/room?agent=${open.agent_id}&tab=work`}><Button size="sm">{t("campaigns.detail.proposals")}</Button></Link>
              )}
              {canApply && open.type !== "rollback" && open.status !== "running" && (open.applied > 0 || !open.linked) && (
                <Button size="sm" variant="danger" className="ml-auto" icon={<Undo2 className="h-4 w-4" />} onClick={() => rollbackOf(open)}>
                  {open.linked ? t("campaigns.rollbackThis") : t("campaigns.rollbackFilter")}
                </Button>
              )}
            </div>
          </div>
        </Drawer>
      )}

      {rollback && (
        <RollbackModal scope={rollback.scope} label={rollback.label} onClose={() => setRollback(null)}
          onStarted={(id) => { setRollback(null); setTracking(id); refresh(); }} />
      )}
      {tracking && <ApplyTracker jobId={tracking} onClose={() => setTracking(null)} onFinished={refresh} />}
    </div>
  );
}
