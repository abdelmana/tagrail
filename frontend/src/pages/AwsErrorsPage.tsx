import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, ShieldAlert } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Badge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card, StatCard } from "../components/ui/Card";
import { Segmented, Select } from "../components/ui/Field";
import { PageHeader, Th } from "../components/ui/Layout";
import { EmptyState, ErrorState, LoadingBlock } from "../components/ui/States";
import { useI18n, type TKey } from "../i18n";
import { api, type ErrorFilter, type ErrorGroupBy, type ErrorStatus } from "../lib/api";
import { useAuth } from "../lib/auth-context";
import { cn } from "../lib/cn";
import { fmtDate, fmtNumber } from "../lib/format";
import { errMsg, useToast } from "../lib/toast-context";
import { ErrorGroupDrawer } from "./aws-errors/ErrorGroupDrawer";
import { GroupTitle } from "./aws-errors/GroupTitle";
import { causeTone, groupFilter } from "./aws-errors/groups";
import { RetryModal } from "./aws-errors/RetryModal";
import { ApplyTracker } from "./remediation/ApplyAll";

const DAYS = [0, 7, 30, 90] as const;

/** Failed tag writes on AWS grouped by cause, account or type; fix snippet and retry once the fix is applied on AWS. */
export default function AwsErrorsPage() {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const by = (params.get("by") as ErrorGroupBy) || "cause";
  const status = (params.get("status") as ErrorStatus) || "open";
  const days = Number(params.get("days") || 0);
  const base: ErrorFilter = {
    status, days: days || undefined, cause: params.get("cause") || undefined, account_id: params.get("account") || undefined,
  };
  const set = (patch: Record<string, string | null>) => setParams((p) => {
    const n = new URLSearchParams(p);
    for (const [k, v] of Object.entries(patch)) {
      if (v) n.set(k, v);
      else n.delete(k);
    }
    return n;
  });
  const [retry, setRetry] = useState<ErrorFilter | null>(null);
  const [tracking, setTracking] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const accounts = useQuery({ queryKey: ["accounts"], queryFn: api.accounts.list });
  const q = useQuery({ queryKey: ["aws-errors", "groups", by, base], queryFn: () => api.remediation.errorGroups(by, base) });
  const items = q.data?.items ?? [];
  const kpi = q.data?.kpi;
  const open = items.find((g) => g.key === params.get("group")) ?? null;
  const filtered = !!(base.cause || base.account_id || days || status !== "open");
  const refresh = () => qc.invalidateQueries({ queryKey: ["aws-errors"] });

  const exportCsv = async () => {
    setExporting(true);
    try {
      await api.remediation.errorsCsv(base);
    } catch (e) {
      toast.push(errMsg(e), "bad");
    } finally {
      setExporting(false);
    }
  };

  return (
    <div>
      <PageHeader icon={<ShieldAlert />} title={t("awsErrors.title")} subtitle={t("awsErrors.subtitle")}
        actions={can("reports:export") && (
          <Button size="sm" icon={<Download className="h-4 w-4" />} loading={exporting} onClick={exportCsv}>{t("common.exportCsv")}</Button>
        )} />

      <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatCard label={t("awsErrors.kpi.open")} value={fmtNumber(kpi?.open ?? 0, locale)} tone="bad" icon={<ShieldAlert className="h-4 w-4" />} />
        <StatCard label={t("awsErrors.kpi.resources")} value={fmtNumber(kpi?.resources ?? 0, locale)} />
        <StatCard label={t("awsErrors.kpi.accounts")} value={fmtNumber(kpi?.accounts ?? 0, locale)} tone="info" />
        <StatCard label={t("awsErrors.kpi.resolved")} value={fmtNumber(kpi?.resolved_30d ?? 0, locale)} tone="ok" />
      </div>

      {kpi && Object.keys(kpi.by_cause).length > 0 && (
        <div className="mb-3 flex flex-wrap gap-1.5">
          {Object.entries(kpi.by_cause).sort((a, b) => b[1] - a[1]).map(([c, n]) => {
            const on = base.cause === c;
            return (
              <button key={c} type="button" aria-pressed={on} onClick={() => set({ cause: on ? null : c, group: null })}
                className={cn("rounded-full border px-2.5 py-1 text-xs transition",
                  on ? "border-accent bg-accent/15 text-accent" : "border-line-strong text-fg-2 hover:border-accent/40")}>
                {t(`awsErrors.cause.${c}` as TKey)} <span className="font-mono">{fmtNumber(n, locale)}</span>
              </button>
            );
          })}
        </div>
      )}

      <div className="mb-3 flex flex-wrap items-center gap-3">
        <span className="text-xs text-fg-3">{t("awsErrors.groupBy.label")}</span>
        <Segmented size="sm" value={by} onChange={(v) => set({ by: v === "cause" ? null : v, group: null })} options={[
          { value: "cause", label: t("awsErrors.groupBy.cause") }, { value: "account", label: t("awsErrors.groupBy.account") },
          { value: "type", label: t("awsErrors.groupBy.type") },
        ]} />
        <Segmented size="sm" value={status} onChange={(v) => set({ status: v === "open" ? null : v, group: null })} options={[
          { value: "open", label: t("awsErrors.status.open") }, { value: "resolved", label: t("awsErrors.status.resolved") },
          { value: "all", label: t("awsErrors.status.all") },
        ]} />
        <Select className="w-auto" aria-label={t("awsErrors.groupBy.account")} value={base.account_id ?? ""}
          onChange={(e) => set({ account: e.target.value || null, group: null })}>
          <option value="">{t("awsErrors.anyAccount")}</option>
          {(accounts.data?.accounts ?? []).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </Select>
        <Select className="w-auto" aria-label={t("awsErrors.col.last")} value={String(days)}
          onChange={(e) => set({ days: e.target.value === "0" ? null : e.target.value, group: null })}>
          {DAYS.map((d) => <option key={d} value={d}>{d ? t(`awsErrors.period.d${d}` as TKey) : t("awsErrors.period.all")}</option>)}
        </Select>
      </div>

      <Card className="overflow-hidden">
        {q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : q.isPending ? <LoadingBlock rows={6} /> : items.length === 0 ? (
          filtered ? (
            <EmptyState title={t("awsErrors.empty.filtered")}
              action={<Button onClick={() => setParams(by === "cause" ? {} : { by })}>{t("awsErrors.clearFilters")}</Button>} />
          ) : (
            <EmptyState icon={<ShieldAlert />} title={t("awsErrors.empty.title")} description={t("awsErrors.empty.text")}
              action={<Link to="/app/remediation"><Button variant="primary">{t("awsErrors.empty.cta")}</Button></Link>} />
          )
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-b border-line bg-panel-2/40">
                <tr>
                  <Th>{t("awsErrors.col.group")}</Th><Th>{t("awsErrors.col.detail")}</Th>
                  <Th className="text-right">{t("awsErrors.col.open")}</Th><Th className="text-right">{t("awsErrors.col.resolved")}</Th>
                  <Th className="text-right">{t("awsErrors.col.resources")}</Th><Th className="text-right">{t("awsErrors.col.accounts")}</Th>
                  <Th>{t("awsErrors.col.last")}</Th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {items.map((g) => (
                  <tr key={g.key} tabIndex={0} className="cursor-pointer transition hover:bg-panel-2/50 focus:bg-panel-2/50 focus:outline-none"
                    onClick={() => set({ group: g.key })} onKeyDown={(e) => e.key === "Enter" && set({ group: g.key })}>
                    <td className="px-4 py-2.5"><GroupTitle g={g} by={by} /></td>
                    <td className="px-4 py-2.5 text-xs text-fg-2">
                      {by === "cause" ? g.types.map((x) => `${x.type} (${x.count})`).join(", ") : (
                        <span className="flex flex-wrap gap-1">
                          {Object.entries(g.causes).sort((a, b) => b[1] - a[1]).slice(0, 4).map(([c, n]) => (
                            <Badge key={c} tone={causeTone(c)}>{t(`awsErrors.cause.${c}` as TKey)} {n}</Badge>
                          ))}
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-2.5 text-right font-mono text-bad">{g.open ? fmtNumber(g.open, locale) : ""}</td>
                    <td className="px-4 py-2.5 text-right font-mono text-ok">{g.resolved ? fmtNumber(g.resolved, locale) : ""}</td>
                    <td className="px-4 py-2.5 text-right font-mono">{fmtNumber(g.resources, locale)}</td>
                    <td className="px-4 py-2.5 text-right font-mono text-fg-2">{fmtNumber(g.accounts, locale)}</td>
                    <td className="whitespace-nowrap px-4 py-2.5 text-xs text-fg-2">{fmtDate(g.last_at, locale)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {open && !retry && !tracking && (
        <ErrorGroupDrawer group={open} by={by} filter={groupFilter(open, by, base)} onClose={() => set({ group: null })}
          onRetry={(f) => setRetry(f)} />
      )}
      {retry && (
        <RetryModal filter={retry} onClose={() => setRetry(null)}
          onDone={(jobId) => { setRetry(null); refresh(); if (jobId) setTracking(jobId); }} />
      )}
      {tracking && <ApplyTracker jobId={tracking} onClose={() => setTracking(null)} onFinished={refresh} />}
    </div>
  );
}
