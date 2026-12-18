import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { AlertOctagon, Fingerprint, GitCompare, History, LineChart, Radar, UserCheck, Wrench } from "lucide-react";
import { Fragment, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Badge } from "../components/ui/Badge";
import { scopeNames } from "../components/scan/scope";
import { Button } from "../components/ui/Button";
import { Card, CardHeader } from "../components/ui/Card";
import { BarList } from "../components/ui/Charts";
import { TrendChart } from "../components/charts/Charts";
import { DrillPanel } from "../components/charts/DrillPanel";
import { useScanCenter } from "../components/scan/useScanCenter";
import { Segmented } from "../components/ui/Field";
import { PageHeader, Th } from "../components/ui/Layout";
import { EmptyState, ErrorState, LoadingBlock } from "../components/ui/States";
import { Tabs } from "../components/ui/Tabs";
import { useI18n, type TKey } from "../i18n";
import { api } from "../lib/api";
import { useAiScreen } from "../lib/ai-context";
import { fmtDate, fmtNumber, fmtPct } from "../lib/format";
import { runTone } from "../lib/tones";
import { CompareTab } from "./insights/CompareTab";
import { RegressionsTab } from "./insights/RegressionsTab";

type Tab = "compare" | "regressions" | "attribution" | "trends" | "scans";
const DAYS = ["7", "30", "90"] as const;

export default function InsightsPage() {
  const { t } = useI18n();
  const [params, setParams] = useSearchParams();
  const tab = (params.get("tab") as Tab) || "compare";
  const [days, setDays] = useState<(typeof DAYS)[number]>("30");
  useAiScreen({ filters: `${tab}, ${days}d` });

  return (
    <div>
      <PageHeader
        icon={<LineChart />}
        title={t("insights.title")}
        subtitle={t("insights.subtitle")}
        actions={<Segmented value={days} onChange={setDays} size="sm" options={DAYS.map((d) => ({ value: d, label: t("insights.days", { n: d }) }))} />}
      />
      <Tabs
        value={tab}
        onChange={(v) => setParams({ tab: v }, { replace: true })}
        className="mb-6"
        tabs={[
          { value: "compare", label: t("insights.tabCompare"), icon: <GitCompare className="h-4 w-4" /> },
          { value: "regressions", label: t("insights.tabRegressions"), icon: <AlertOctagon className="h-4 w-4" /> },
          { value: "attribution", label: t("insights.tabAttribution"), icon: <Fingerprint className="h-4 w-4" /> },
          { value: "trends", label: t("insights.tabTrends"), icon: <LineChart className="h-4 w-4" /> },
          { value: "scans", label: t("insights.tabScans"), icon: <Radar className="h-4 w-4" /> },
        ]}
      />
      <div className="animate-fade-up">
        {tab === "compare" && <CompareTab />}
        {tab === "regressions" && <RegressionsTab days={Number(days)} />}
        {tab === "attribution" && <Attribution days={Number(days)} />}
        {tab === "trends" && <Trends days={Number(days)} />}
        {tab === "scans" && <Scans />}
      </div>
    </div>
  );
}

function Attribution({ days }: { days: number }) {
  const { t, locale } = useI18n();
  const q = useQuery({ queryKey: ["attribution", days], queryFn: () => api.reports.attribution(days), placeholderData: keepPreviousData });
  const s = useQuery({ queryKey: ["regressions", "summary", days, undefined], queryFn: () => api.reports.regressionSummary(days) });
  if (q.isError) return <ErrorState error={q.error} />;
  if (q.isPending) return <LoadingBlock rows={6} />;
  const d = q.data;
  const total = d.tools.reduce((sum, x) => sum + x.count, 0);
  const fixers = Object.entries(s.data?.by_closer ?? {}).filter(([, n]) => n > 0);
  return (
    <div className="space-y-4">
      <div className="grid gap-4 lg:grid-cols-3">
        <Card>
          <CardHeader title={t("insights.actors")} subtitle={t("insights.actorsHint")} icon={<Fingerprint className="h-4 w-4" />} />
          <div className="p-4">
            {d.actors.length === 0 ? <EmptyState className="py-8" title={t("insights.noRegressions")} /> : (
              <BarList tone="bad" items={d.actors.map((a) => ({ key: a.actor, label: a.actor === "unattributed" ? t("command.unattributed") : a.actor, sub: Object.entries(a.tools).map(([k, v]) => `${k}:${v}`).join(" · "), value: a.count }))} />
            )}
          </div>
        </Card>
        <Card>
          <CardHeader title={t("insights.tools")} subtitle={t("insights.toolsHint")} icon={<Wrench className="h-4 w-4" />} />
          <div className="p-4">
            {d.tools.length === 0 ? <EmptyState className="py-8" title="—" /> : (
              <BarList items={d.tools.map((x) => ({ key: x.tool, label: x.tool, value: x.count, sub: fmtPct((100 * x.count) / Math.max(1, total), locale) }))} />
            )}
            <p className="mt-4 rounded-lg bg-accent/5 p-3 text-xs text-fg-2">{t("insights.toolsAdvice")}</p>
          </div>
        </Card>
        <Card>
          <CardHeader title={t("insights.reg.fixers")} subtitle={t("insights.reg.fixersHint")} icon={<UserCheck className="h-4 w-4" />} />
          <div className="p-4">
            {fixers.length === 0 ? <EmptyState className="py-8" title={t("insights.reg.noFixers")} /> : (
              <BarList tone="ok" items={fixers.sort((a, b) => b[1] - a[1]).map(([k, n]) => ({ key: k, label: t(`insights.reg.closer.${k}` as TKey), value: n }))} />
            )}
          </div>
        </Card>
      </div>
    </div>
  );
}

function Trends({ days }: { days: number }) {
  const { t } = useI18n();
  const [date, setDate] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["trends", days], queryFn: () => api.reports.trends(days), placeholderData: keepPreviousData });
  const extra = useMemo(() => (q.data ?? []).length ? [
    { name: t("insights.regressions"), color: "bad" as const, values: (q.data ?? []).map((p) => p.regressions), axis: "count" as const },
    { name: t("insights.remediatedSeries"), color: "ok" as const, values: (q.data ?? []).map((p) => p.remediated ?? 0), axis: "count" as const },
    { name: t("insights.fixedSeries"), color: "accent" as const, values: (q.data ?? []).map((p) => p.fixed), axis: "count" as const },
  ] : [], [q.data, t]);
  if (q.isError) return <ErrorState error={q.error} />;
  if (q.isPending) return <LoadingBlock rows={6} />;
  if (q.data.length < 1) return <Card><EmptyState icon={<History />} title={t("command.trendEmpty")} description={t("command.trendEmptyText")} /></Card>;
  return (
    <div className="grid gap-4">
      <Card>
        <CardHeader title={t("command.trend")} subtitle={t("charts.trendClick")} />
        <div className="p-3">
          <TrendChart points={q.data} extra={extra} height={320} onPick={setDate} />
        </div>
      </Card>
      {date && <DrillPanel key={date} drill={{ date }} scope={{}} onClose={() => setDate(null)} />}
    </div>
  );
}

function Scans() {
  const [, setParams] = useSearchParams();
  const { t, locale } = useI18n();
  const [open, setOpen] = useState<string | null>(null);
  const scanCenter = useScanCenter();
  const q = useQuery({ queryKey: ["scans", "history"], queryFn: () => api.scans.list(50) });
  if (q.isError) return <ErrorState error={q.error} />;
  if (q.isPending) return <LoadingBlock rows={6} />;
  if (q.data.length === 0) return <Card><EmptyState icon={<Radar />} title={t("insights.noScans")} /></Card>;
  return (
    <Card className="overflow-hidden">
      <table className="w-full text-sm">
        <thead className="border-b border-line bg-panel-2/40">
          <tr><Th>{t("insights.when")}</Th><Th>{t("insights.status")}</Th><Th>{t("insights.trigger")}</Th><Th>{t("command.resources")}</Th><Th>{t("command.complianceRate")}</Th><Th>{t("insights.regressions")}</Th><Th><span title={t("insights.closedRegressionsHint")}>{t("insights.closedRegressions")}</span></Th><Th>{t("insights.fixed")}</Th><Th>{t("insights.discovered")}</Th><Th>{t("insights.deleted")}</Th><Th>{t("insights.errors")}</Th></tr>
        </thead>
        <tbody className="divide-y divide-line">
          {q.data.map((s) => (
            <Fragment key={s.id}>
              <tr className="cursor-pointer hover:bg-panel-2/40" onClick={() => setOpen(open === s.id ? null : s.id)}>
                <td className="whitespace-nowrap px-4 py-3 text-xs">{fmtDate(s.started_at, locale)}</td>
                <td className="px-4 py-3"><Badge tone={runTone(s.status)} dot>{t(`runStatus.${s.status}` as TKey)}</Badge></td>
                <td className="px-4 py-3 text-xs text-fg-2">
                  {s.trigger} · {s.triggered_by}
                  {s.scope_kind === "targeted" && (
                    <span className="ml-2 inline-flex items-center gap-1" title={scopeNames(s).full}>
                      <Badge tone="accent">{t("scanCenter.targeted")}</Badge>{scopeNames(s).short}
                    </span>
                  )}
                </td>
                <td className="px-4 py-3 font-mono text-xs">{fmtNumber(s.total, locale)}</td>
                <td className="px-4 py-3 font-mono text-xs">{fmtPct(s.compliance_rate, locale)}</td>
                <td className="px-4 py-3 font-mono text-xs text-bad">{s.regressions}</td>
                <td className="px-4 py-3 font-mono text-xs" onClick={(ev) => ev.stopPropagation()}>
                  {s.regressions_closed ? (
                    <button type="button" className="text-ok underline-offset-2 hover:underline"
                      onClick={() => setParams({ tab: "regressions", status: "closed", scan: s.id })}>{s.regressions_closed}</button>
                  ) : "0"}
                </td>
                <td className="px-4 py-3 font-mono text-xs text-ok">{s.fixed}</td>
                <td className="px-4 py-3 font-mono text-xs">{s.discovered ? `+${fmtNumber(s.discovered, locale)}` : "0"}</td>
                <td className="px-4 py-3 font-mono text-xs">{s.deleted ? `−${fmtNumber(s.deleted, locale)}` : "0"}</td>
                <td className="px-4 py-3 font-mono text-xs">{s.errors.length ? <span className="text-warn">{s.errors.length}</span> : "0"}</td>
              </tr>
              {open === s.id && (
                <tr>
                  <td colSpan={11} className="bg-panel-2/30 px-4 py-4">
                    <Button size="xs" variant="secondary" className="mb-3" icon={<Radar className="h-3.5 w-3.5" />} onClick={() => scanCenter.open(s.id)}>
                      {t("scanCenter.open")}
                    </Button>
                    <div className="grid gap-4 md:grid-cols-2">
                      <div>
                        <div className="label mb-2">{t("command.byAccount")}</div>
                        <ul className="space-y-1 text-xs">
                          {Object.entries(s.by_account).map(([id, a]) => <li key={id} className="flex justify-between"><span>{a.name}</span><span className="font-mono text-fg-2">{a.compliant}/{a.total} · {a.score}</span></li>)}
                        </ul>
                      </div>
                      <div>
                        <div className="label mb-2">{t("insights.errors")}</div>
                        {s.errors.length === 0 ? <p className="text-xs text-fg-3">—</p> : (
                          <ul className="space-y-1 text-xs">{s.errors.slice(0, 10).map((e, i) => <li key={i} className="text-warn">{e.account} {e.region ? `(${e.region})` : ""}: <span className="text-fg-2">{e.error}</span></li>)}</ul>
                        )}
                      </div>
                    </div>
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </Card>
  );
}
