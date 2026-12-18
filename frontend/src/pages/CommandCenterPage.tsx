import { keepPreviousData, useQuery } from "@tanstack/react-query";
import {
  Activity, AlertOctagon, ArrowRight, Bot, Building2, CheckCircle2, Circle, Code2, Gauge, Layers3, Radar,
  ShieldCheck, Sparkles, TrendingUp, Wand2,
} from "lucide-react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useState } from "react";
import { BriefingCard } from "../components/ai/BriefingCard";
import { FilterBar } from "../components/filters/FilterBar";
import { Badge, PulseDot } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card, CardHeader, StatCard } from "../components/ui/Card";
import { BarList, MiniBar, ScoreRing } from "../components/ui/Charts";
import { BreakdownChart, DonutChart, TrendChart } from "../components/charts/Charts";
import { DrillPanel, type Drill } from "../components/charts/DrillPanel";
import { useScanCenter } from "../components/scan/useScanCenter";
import { useChartPalette } from "../lib/charts";
import { PageHeader } from "../components/ui/Layout";
import { Busy, EmptyState, ErrorState, LoadingBlock, ProgressBar, Skeleton } from "../components/ui/States";
import { useI18n, type TKey } from "../i18n";
import { api, type Overview } from "../lib/api";
import { useAuth } from "../lib/auth-context";
import { cn } from "../lib/cn";
import { fmtNumber, fmtPct, fmtRelative, shortArn } from "../lib/format";
import { eventTone, runTone } from "../lib/tones";
import { AccountsCard } from "./command/AccountsCard";
import { FleetFreshness } from "./command/FleetFreshness";
import { OutOfScopeCard } from "./command/OutOfScopeCard";
import { ExportMenu } from "../components/reports/ExportMenu";

function Onboarding({ hasTaxonomy, hasAccount, hasScan, hasAI }: { hasTaxonomy: boolean; hasAccount: boolean; hasScan: boolean; hasAI: boolean }) {
  const { t } = useI18n();
  const steps: { done: boolean; title: TKey; text: TKey; to: string; icon: typeof ShieldCheck }[] = [
    { done: hasTaxonomy, title: "command.ob1", text: "command.ob1Text", to: "/app/taxonomy", icon: ShieldCheck },
    { done: hasAccount, title: "command.ob2", text: "command.ob2Text", to: "/app/accounts", icon: Building2 },
    { done: hasScan, title: "command.ob3", text: "command.ob3Text", to: "/app/inventory", icon: Radar },
    { done: hasAI, title: "command.ob4", text: "command.ob4Text", to: "/app/settings?tab=ai", icon: Sparkles },
  ];
  const done = steps.filter((s) => s.done).length;
  return (
    <Card className="ring-gradient mb-6 overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-4 px-5 pt-5">
        <div>
          <h3 className="font-display text-lg font-semibold">{t("command.obTitle")}</h3>
          <p className="text-xs text-fg-3">{t("command.obText")}</p>
        </div>
        <div className="w-48">
          <div className="mb-1 text-right text-2xs text-fg-3">{done}/{steps.length}</div>
          <ProgressBar value={done} max={steps.length} />
        </div>
      </div>
      <div className="grid gap-3 p-5 md:grid-cols-4">
        {steps.map((s) => (
          <Link key={s.title} to={s.to} className={cn("group rounded-xl border p-4 transition", s.done ? "border-ok/30 bg-ok/5" : "border-line bg-panel-2/40 hover:border-accent/40")}>
            <div className="flex items-center justify-between">
              <s.icon className={cn("h-5 w-5", s.done ? "text-ok" : "text-accent")} />
              {s.done ? <CheckCircle2 className="h-4 w-4 text-ok" /> : <Circle className="h-4 w-4 text-fg-3" />}
            </div>
            <div className="mt-3 text-sm font-medium">{t(s.title)}</div>
            <div className="mt-1 text-xs text-fg-3">{t(s.text)}</div>
          </Link>
        ))}
      </div>
    </Card>
  );
}

const IAC_STATES = [
  { key: "iac", bar: "bg-accent", text: "text-accent" },
  { key: "manual", bar: "bg-warn", text: "text-warn" },
  { key: "unknown", bar: "bg-fg-3/40", text: "text-fg-3" },
] as const;

function IacCard({ iac, onOpen }: { iac: NonNullable<Overview["iac"]>; onOpen: (m: string) => void }) {
  const { t, locale } = useI18n();
  const p = useChartPalette();
  const total = IAC_STATES.reduce((s, x) => s + iac[x.key].total, 0);
  if (!total) return null;
  const pct = (n: number) => (100 * n) / total;
  const colors = { iac: p.accent, manual: p.warn, unknown: p.alpha(p.fg3, 0.45) };
  return (
    <Card className="mt-4">
      <CardHeader title={t("iac.title")} subtitle={t("iac.share", { pct: fmtPct(pct(iac.iac.total), locale) })} icon={<Code2 className="h-4 w-4" />} />
      <div className="grid items-center gap-6 p-5 md:grid-cols-[220px,1.4fr,1fr]">
        <DonutChart height={200} center={fmtPct(pct(iac.iac.total), locale)} onPick={onOpen}
          slices={IAC_STATES.map((s) => ({ key: s.key, label: t(`iac.${s.key}` as TKey), value: iac[s.key].total, color: colors[s.key] }))} />
        <div>
          <ul className="space-y-1">
            <li className="hidden items-center gap-3 px-2 text-2xs uppercase tracking-wide text-fg-3 sm:flex">
              <span className="w-2.5" /><span className="flex-1" />
              <span>{t("command.resources")}</span><span className="w-14 text-right">%</span>
              <span className="w-40">{t("command.complianceRate")}</span>
            </li>
            {IAC_STATES.map((s) => (
              <li key={s.key}>
                <button type="button" onClick={() => onOpen(s.key)} className="flex w-full items-center gap-3 rounded-lg px-2 py-1.5 text-sm hover:bg-panel-2">
                  <span className={cn("h-2.5 w-2.5 shrink-0 rounded-full", s.bar)} />
                  <span className="flex-1 text-left">{t(`iac.${s.key}` as TKey)}</span>
                  <span className="font-mono text-xs text-fg-2">{fmtNumber(iac[s.key].total, locale)}</span>
                  <span className={cn("w-14 text-right font-mono text-2xs", s.text)}>{fmtPct(pct(iac[s.key].total), locale)}</span>
                  <span className="hidden w-40 items-center gap-2 text-2xs text-fg-3 sm:flex">
                    <MiniBar value={iac[s.key].rate} />
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </div>
        <div>
          <div className="label mb-2">{t("iac.tools")}</div>
          {iac.tools.length === 0 ? <p className="text-xs text-fg-3">—</p> : (
            <BarList items={iac.tools.map((x) => ({ key: x.tool, label: x.tool, value: x.count }))} onClick={() => onOpen("iac")} formatValue={(v) => fmtNumber(v, locale)} />
          )}
        </div>
      </div>
    </Card>
  );
}

export default function CommandCenterPage() {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const [drill, setDrill] = useState<Drill | null>(null);
  const scanCenter = useScanCenter();
  const accountId = params.get("account_id") ?? "";
  const resourceType = params.get("resource_type") ?? "";
  const scoped = !!(accountId || resourceType);
  const scope = { account_id: accountId || undefined, resource_type: resourceType || undefined };
  const setScope = (k: "account_id" | "resource_type", v: string) =>
    setParams((p) => { const n = new URLSearchParams(p); if (v) n.set(k, v); else n.delete(k); return n; }, { replace: true });
  // Inventory deep links keep the current scope.
  const inventoryUrl = (extra: Record<string, string> = {}) =>
    `/app/inventory?${new URLSearchParams(Object.entries({ ...scope, ...extra }).filter((e): e is [string, string] => !!e[1]))}`;
  const ov = useQuery({
    queryKey: ["overview", accountId, resourceType], queryFn: () => api.reports.overview(scope),
    refetchInterval: 60_000, placeholderData: keepPreviousData,
  });
  const trends = useQuery({
    queryKey: ["trends", 30, accountId, resourceType], queryFn: () => api.reports.trends(30, scope), placeholderData: keepPreviousData,
  });
  const accountTrends = useQuery({
    queryKey: ["trends-accounts", 30, resourceType], queryFn: () => api.reports.accountTrends(30, resourceType || undefined),
    placeholderData: keepPreviousData,
  });
  const regs = useQuery({
    queryKey: ["regressions", 7, accountId, resourceType], queryFn: () => api.reports.regressions(7, undefined, scope, 10),
    placeholderData: keepPreviousData,
  });
  const tax = useQuery({ queryKey: ["taxonomy"], queryFn: api.taxonomy.get, enabled: can("taxonomy:read") });
  const ai = useQuery({ queryKey: ["ai-config"], queryFn: api.settings.ai, enabled: can("settings:read") });

  if (ov.isError) return <ErrorState error={ov.error} onRetry={() => ov.refetch()} retryLabel={t("common.retry")} />;
  const d = ov.data;
  const k = d?.kpis;
  const showOnboarding =
    d && (!d.accounts || !d.last_scan || (tax.data && tax.data.dimensions.length === 0) || (ai.data && !ai.data.enabled));

  return (
    <div>
      <PageHeader
        icon={<Gauge />}
        title={t("command.title")}
        subtitle={d?.fleet ? <FleetFreshness fleet={d.fleet} scoped={!!accountId} />
          : d?.last_scan ? t("command.lastScan", { when: fmtRelative(d.last_scan.finished_at ?? d.last_scan.started_at, locale) }) : t("command.subtitle")}
        actions={
          <ExportMenu onCsv={() => api.inventory.exportCsv(scope)} scope={{
            accountIds: accountId ? [accountId] : [], resourceTypes: resourceType ? [resourceType] : [],
            accountLabels: accountId ? [d?.by_account.find((a) => a.account_id === accountId)?.name ?? accountId] : [],
          }} />
        }
      />

      {showOnboarding && (
        <Onboarding hasTaxonomy={(tax.data?.dimensions.length ?? 1) > 0} hasAccount={!!d.accounts} hasScan={!!d.last_scan} hasAI={ai.data ? ai.data.enabled : true} />
      )}

      {d?.running_scan && (
        <Card className="mb-6 flex cursor-pointer items-center gap-4 p-4 transition hover:border-accent/40" onClick={() => scanCenter.open(d.running_scan!.id)}>
          <PulseDot tone="accent" />
          <div className="flex-1">
            <div className="text-sm font-medium">{t("command.scanRunning")}</div>
            {d.running_scan.progress.v === 2
              ? <ProgressBar className="mt-2" value={d.running_scan.progress.percent ?? 0} max={100} />
              : <ProgressBar className="mt-2" value={d.running_scan.progress.done ?? 0} max={d.running_scan.progress.total ?? 1} />}
          </div>
          <span className="font-mono text-xs text-fg-3">{fmtNumber(d.running_scan.progress.resources ?? 0, locale)} {t("command.resources")}</span>
          <Button size="sm" variant="secondary">{t("scanCenter.open")}</Button>
        </Card>
      )}

      {d && (d.facets || scoped) && (
        <FilterBar className="mb-4" copyLink={scoped} values={{ account_id: accountId, resource_type: resourceType }}
          onChange={(key, v) => setScope(key as "account_id" | "resource_type", (v as string | null) ?? "")}
          onClear={() => setParams({}, { replace: true })}
          fields={[
            { key: "account_id", label: t("filters.f.account"), icon: <Building2 />, type: "select", pinned: true,
              options: (d.facets?.accounts ?? []).map((f) => ({ value: f.value, label: f.label ?? f.value, count: f.count })) },
            { key: "resource_type", label: t("filters.f.type"), icon: <Layers3 />, type: "select", pinned: true, mono: true,
              options: (d.facets?.resource_types ?? []).map((f) => ({ value: f.value, count: f.count })) },
          ]} />
      )}

      {can("assistant:use") && d?.last_scan && !scoped && <BriefingCard />}

      <Busy busy={ov.isPlaceholderData || trends.isPlaceholderData || regs.isPlaceholderData}>
      <div className="grid gap-4 lg:grid-cols-[320px,1fr]">
        <Card className="flex flex-col items-center justify-center p-6">
          {k ? (
            <>
              <ScoreRing value={k.compliance_rate} size={190} label={t("command.complianceRate")} sublabel={t("command.weightedScore", { score: fmtNumber(k.score, locale, 1) })} />
              <div className="mt-6 grid w-full grid-cols-2 gap-3 text-center">
                <div className="rounded-xl bg-ok/10 p-3"><div className="font-display text-xl font-semibold text-ok">{fmtNumber(k.compliant, locale)}</div><div className="text-2xs text-fg-3">{t("command.compliant")}</div></div>
                <div className="rounded-xl bg-bad/10 p-3"><div className="font-display text-xl font-semibold text-bad">{fmtNumber(k.non_compliant, locale)}</div><div className="text-2xs text-fg-3">{t("command.nonCompliant")}</div></div>
              </div>
              {(d?.tolerated ?? 0) > 0 && (
                <p className="mt-3 text-center text-2xs text-warn" title={t("inventory.warningsHint")}>{t("command.tolerated", { n: fmtNumber(d?.tolerated, locale) })}</p>
              )}
              {(k.auto_waived ?? 0) > 0 && k.compliance_rate_with_auto != null && (() => {
                const delta = k.compliance_rate_with_auto - (k.compliance_rate ?? 0);
                return (
                  <button type="button" title={t("command.withAutoHint", { n: fmtNumber(k.auto_waived, locale) })}
                    onClick={() => navigate(`/app/inventory?exemptions=1${accountId ? `&account_id=${accountId}` : ""}`)}
                    className={`mt-2 text-center text-2xs hover:underline ${delta <= -1 ? "text-warn" : "text-fg-3"}`}>
                    {t("command.withAuto", { rate: `${fmtNumber(k.compliance_rate_with_auto, locale, 1)} %`,
                      delta: `${delta > 0 ? "+" : delta < 0 ? "−" : "±"}${fmtNumber(Math.abs(delta), locale, 1)}` })}
                  </button>
                );
              })()}
            </>
          ) : (
            <Skeleton className="h-48 w-48 rounded-full" />
          )}
        </Card>

        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <StatCard label={t("command.resources")} value={fmtNumber(k?.total, locale)} hint={t("command.accountsHint", { n: d?.accounts ?? 0, waived: k?.waived ?? 0 })} icon={<Layers3 className="h-4 w-4" />} onClick={() => navigate(inventoryUrl())} />
          <StatCard label={t("command.regressions7d")} value={fmtNumber(d?.regressions_7d, locale)} hint={t("command.regressionsHint")} icon={<AlertOctagon className="h-4 w-4" />} tone="bad" onClick={() => navigate("/app/insights")} />
          <StatCard label={t("command.pending")} value={fmtNumber(d?.pending_proposals, locale)} hint={t("command.pendingHint", { n: d?.approved_proposals ?? 0 })} icon={<Wand2 className="h-4 w-4" />} tone="warn" onClick={() => navigate("/app/remediation")} />
          <StatCard label={t("command.fixed7d")} value={fmtNumber(d?.fixed_7d, locale)} hint={t("command.fixedHint", { n: d?.applied_7d ?? 0 })} icon={<CheckCircle2 className="h-4 w-4" />} tone="ok" />

          <Card className="sm:col-span-2 xl:col-span-4">
            <CardHeader title={t("command.trend")} subtitle={t("charts.trendClick")} icon={<TrendingUp className="h-4 w-4" />} />
            <div className="px-3 pb-3 pt-2">
              {trends.isPending ? (
                <Skeleton className="m-2 h-52" />
              ) : trends.data && trends.data.length > 0 ? (
                <TrendChart points={trends.data} onPick={(date) => setDrill({ date })} />
              ) : (
                <EmptyState className="py-10" title={t("command.trendEmpty")} description={t(resourceType ? "command.trendScopedEmpty" : "command.trendEmptyText")} />
              )}
            </div>
          </Card>
        </div>
      </div>

      {drill?.date && <div className="mt-4"><DrillPanel key={`d-${drill.date}`} drill={drill} scope={scope} onClose={() => setDrill(null)} /></div>}

      <div className="mt-4">
        <AccountsCard rows={d?.by_account} trends={accountTrends.data} selected={accountId} onSelect={(id) => setScope("account_id", id)}
          aside={d && d.by_service.length > 0 && (
            <>
              <div className="label mb-2">{t("command.byService")}</div>
              <div className="flex max-h-[22rem] flex-wrap content-start gap-1.5 overflow-y-auto">
                {d.by_service.map((s) => (
                  <button key={s.service} type="button" onClick={() => navigate(inventoryUrl({ service: s.service }))} className="rounded-md border border-line px-2 py-1 font-mono text-2xs text-fg-2 hover:border-accent/40">
                    {s.service} <span className={cn((s.rate ?? 0) >= 90 ? "text-ok" : (s.rate ?? 0) >= 60 ? "text-warn" : "text-bad")}>{fmtPct(s.rate, locale)}</span>
                  </button>
                ))}
              </div>
            </>
          )} />
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title={t("command.topViolations")} subtitle={t("charts.topClick")} icon={<ShieldCheck className="h-4 w-4" />} />
          <div className="p-4">
            {!d ? <LoadingBlock rows={4} /> : d.top_violations.length ? (
              <BreakdownChart mode="count" onPick={(key) => setDrill({ violatedKey: key })}
                items={d.top_violations.map((v) => ({ key: v.key, label: v.key, count: v.count,
                  share: d.kpis.total ? Math.round((1000 * v.count) / d.kpis.total) / 10 : null }))} />
            ) : (
              <EmptyState className="py-8" title={t("command.noViolations")} />
            )}
          </div>
        </Card>

        <Card>
          <CardHeader title={t("command.liveFeed")} subtitle={t("command.liveFeedHint")} icon={<Activity className="h-4 w-4" />} actions={<Link to="/app/insights" className="flex items-center gap-1 text-xs text-accent hover:underline">{t("common.seeAll")} <ArrowRight className="h-3 w-3" /></Link>} />
          <ul className="divide-y divide-line p-2">
            {regs.isPending ? <LoadingBlock rows={4} /> : (regs.data ?? []).length === 0 ? (
              <EmptyState className="py-8" icon={<CheckCircle2 />} title={t("command.noRegressions")} />
            ) : (regs.data ?? []).slice(0, 7).map((e) => (
              <li key={e.id}>
                <button type="button" onClick={() => e.resource && navigate(`/app/inventory?resource=${e.resource.id}`)} className="flex w-full items-start gap-3 rounded-lg px-2 py-2.5 text-left hover:bg-panel-2/60">
                  <Badge tone={eventTone(e.kind)} dot>{t(`events.${e.kind}` as TKey)}</Badge>
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-mono text-xs">{e.resource ? e.resource.name || shortArn(e.resource.arn) : "—"}</div>
                    <div className="truncate text-2xs text-fg-3">
                      {e.actor ? t("command.by", { actor: e.actor, tool: e.tool ?? "?" }) : t("command.unattributed")} · {fmtRelative(e.at, locale)}
                    </div>
                  </div>
                </button>
              </li>
            ))}
          </ul>
        </Card>
      </div>
      {drill?.violatedKey && <div className="mt-4"><DrillPanel key={`t-${drill.violatedKey}`} drill={drill} scope={scope} onClose={() => setDrill(null)} /></div>}
      {d?.iac && <IacCard iac={d.iac} onOpen={(m) => navigate(inventoryUrl({ managed_by: m }))} />}
      {d?.last_scan && <OutOfScopeCard accountId={accountId} />}
      </Busy>

      {d && d.recent_agent_runs.length > 0 && (
        <Card className="mt-4">
          <CardHeader title={t("command.agentActivity")} icon={<Bot className="h-4 w-4" />} actions={<Link to="/app/agents" className="text-xs text-accent hover:underline">{t("common.seeAll")}</Link>} />
          <ul className="grid gap-2 p-4 md:grid-cols-2 xl:grid-cols-3">
            {d.recent_agent_runs.map((r) => (
              <li key={r.id} className="rounded-xl border border-line bg-panel-2/40 p-3">
                <div className="flex items-center justify-between"><Badge tone={runTone(r.status)} dot>{t(`runStatus.${r.status}` as TKey)}</Badge><span className="text-2xs text-fg-3">{fmtRelative(r.started_at, locale)}</span></div>
                <p className="mt-2 line-clamp-2 text-xs text-fg-2">{r.summary || "…"}</p>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
