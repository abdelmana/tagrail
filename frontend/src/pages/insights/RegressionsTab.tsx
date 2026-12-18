import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { AlertOctagon, Building2, CheckCircle2, Clock, Copy, Download, Fingerprint, History, Loader2, Radar, ScanLine, Sparkles, Timer, UserCheck, Wrench } from "lucide-react";
import { Fragment, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { AiButton, AiDisclaimer, StreamCursor, TokenChip } from "../../components/ai/kit";
import { Markdown } from "../../components/ai/Markdown";
import { FilterBar } from "../../components/filters/FilterBar";
import { asList, type FilterField } from "../../components/filters/types";
import { useScanCenter } from "../../components/scan/useScanCenter";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Card, CardHeader, StatCard } from "../../components/ui/Card";
import { Th } from "../../components/ui/Layout";
import { Busy, EmptyState, ErrorState, LoadingBlock } from "../../components/ui/States";
import { useI18n, type TKey } from "../../i18n";
import { api, type Closer, type RegressionQuery, type RegressionRow, type RegressionSummary } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { fmtDate, fmtNumber, fmtPct, fmtRelative, shortArn } from "../../lib/format";
import { useToast } from "../../lib/toast-context";
import { useAiStream } from "../../lib/useAiStream";
import { list, str, useUrlFilters } from "../../lib/useUrlFilters";
import { RestoreBadge, RevertBar, RevertModal } from "../remediation/RevertRegressions";

const FILTERS = { status: str("all"), cause: list(), closer: list(), actor: str(), account_id: str(), scan: str() };
const CAUSES = ["fixed", "remediated", "rescored", "deleted"] as const;
const CLOSER_GROUPS: Record<string, Closer[]> = {
  tagrail: ["agent", "tagrail_user"], iac: ["iac"], console: ["console"], script: ["script"],
  other: ["other", "unknown", "pending"], taxonomy: ["taxonomy"], deletion: ["deletion"],
};
const OWNER_TOOLS: Closer[] = ["iac", "console", "script", "other"];

/** Analyses › Regressions: one table of open and closed regressions, with cause and who closed them. */
export function RegressionsTab({ days }: { days: number }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const navigate = useNavigate();
  const scanCenter = useScanCenter();
  const f = useUrlFilters(FILTERS);
  const v = f.values;
  const [explain, setExplain] = useState<string | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [revert, setRevert] = useState<string[] | null>(null);
  const canRevert = can("remediation:propose");
  const accountId = (v.account_id as string) || undefined;

  const query: RegressionQuery = {
    days, status: ((v.status as string) || "all") as RegressionQuery["status"],
    cause: asList(v.cause).join(",") || undefined,
    closer: asList(v.closer).flatMap((g) => CLOSER_GROUPS[g] ?? []).join(",") || undefined,
    actor: (v.actor as string) || undefined, account_id: accountId, scan_id: (v.scan as string) || undefined,
  };
  const rows = useQuery({ queryKey: ["regressions", "lifecycle", query], queryFn: () => api.reports.lifecycle(query), placeholderData: keepPreviousData });
  const summary = useQuery({ queryKey: ["regressions", "summary", days, accountId], queryFn: () => api.reports.regressionSummary(days, { account_id: accountId }) });
  const accounts = useQuery({ queryKey: ["accounts"], queryFn: api.accounts.list, enabled: can("accounts:read") });
  const scans = useQuery({ queryKey: ["scans", "history"], queryFn: () => api.scans.list(50), enabled: !!v.scan });
  const scanDate = scans.data?.find((s) => s.id === v.scan)?.started_at;
  const toggle = (id: string) => setPicked((cur) => {
    const next = new Set(cur);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return next;
  });

  const actors = [...new Set((rows.data ?? []).map((r) => r.actor).filter((a): a is string => !!a))];
  if (v.actor && !actors.includes(v.actor as string)) actors.push(v.actor as string);
  const fields: FilterField[] = [
    { key: "cause", label: t("insights.reg.filter.cause"), icon: <CheckCircle2 />, type: "select", multi: true, pinned: true,
      options: CAUSES.map((c) => ({ value: c, label: t(`insights.reg.cause.${c}` as TKey) })) },
    { key: "closer", label: t("insights.reg.filter.closer"), icon: <UserCheck />, type: "select", multi: true, pinned: true,
      options: Object.keys(CLOSER_GROUPS).map((g) => ({ value: g, label: t(`insights.reg.closerGroup.${g}` as TKey) })) },
    { key: "account_id", label: t("filters.f.account"), icon: <Building2 />, type: "select",
      options: (accounts.data?.accounts ?? []).map((a) => ({ value: a.id, label: a.name })) },
    { key: "actor", label: t("insights.reg.filter.actor"), icon: <Fingerprint />, type: "select", mono: true,
      options: actors.map((a) => ({ value: a })) },
    { key: "scan", label: t("insights.reg.filter.scan"), icon: <ScanLine />, type: "select", hidden: true,
      options: v.scan ? [{ value: v.scan as string, label: t("insights.reg.scanFilter", { date: scanDate ? fmtDate(scanDate, locale) : "…" }) }] : [] },
  ];
  const filtered = !!(v.status !== "all" || asList(v.cause).length || asList(v.closer).length || v.actor || v.account_id || v.scan);

  return (
    <div className="space-y-4">
      <Kpis s={summary.data} />
      <Card className="overflow-hidden">
        <CardHeader
          title={t("insights.reg.title", { n: fmtNumber(rows.data?.length ?? 0, locale) })}
          subtitle={t("insights.reg.hint")}
          actions={can("reports:export") ? (
            <Button size="sm" variant="secondary" icon={<Download className="h-4 w-4" />} onClick={() => api.reports.regressionsCsv(query)}>{t("common.exportCsv")}</Button>
          ) : undefined}
        />
        <div className="px-4 pt-3">
          <FilterBar fields={fields} values={v} onChange={(k, x) => f.set(k as keyof typeof FILTERS, x)} onClear={() => f.clear()}
            quick={{ value: (v.status as string) || "all", onChange: (x) => f.set("status", x || "all"),
              options: (["all", "open", "closed"] as const).map((s) => ({ value: s, label: t(`insights.reg.quick.${s}` as TKey) })) }}
            total={rows.data?.length} totalLabel={(n) => t("insights.reg.title", { n })} fetching={rows.isFetching} />
        </div>
        <div className="mt-3">
          {rows.isError ? <ErrorState error={rows.error} /> : rows.isPending ? <LoadingBlock rows={6} /> : rows.data.length === 0 ? (
            filtered ? (
              <EmptyState icon={<AlertOctagon />} title={t("insights.reg.emptyFiltered")}
                action={<Button size="sm" variant="secondary" onClick={() => f.clear()}>{t("insights.reg.clearFilters")}</Button>} />
            ) : (
              <EmptyState icon={<AlertOctagon />} title={t("insights.noRegressions")} description={t("insights.reg.emptyText")}
                action={<Button size="sm" variant="secondary" icon={<Radar className="h-4 w-4" />} onClick={() => scanCenter.open("new")}>{t("insights.reg.openScanCenter")}</Button>} />
            )
          ) : (
            <Busy busy={rows.isPlaceholderData}>
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="border-y border-line bg-panel-2/40">
                    <tr>
                      {canRevert && <Th className="w-8"><span className="sr-only">{t("remediation.revert.button")}</span></Th>}
                      <Th>{t("insights.reg.col.status")}</Th><Th>{t("insights.reg.col.opened")}</Th><Th>{t("inventory.colResource")}</Th>
                      <Th>{t("insights.what")}</Th><Th>{t("insights.reg.col.by")}</Th><Th>{t("insights.reg.col.closure")}</Th>
                      {(canRevert || can("assistant:use")) && <Th />}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line">
                    {rows.data.map((e) => (
                      <Fragment key={e.id}>
                        <Row e={e} canRevert={canRevert} picked={picked.has(e.id)} onPick={() => toggle(e.id)}
                          onOpen={() => e.resource && navigate(`/app/inventory?resource=${e.resource.id}`)}
                          onActor={(a) => f.set("actor", a)} onRevert={() => setRevert([e.id])}
                          onExplain={() => setExplain(explain === e.id ? null : e.id)} />
                        {explain === e.id && (
                          <tr><td colSpan={8} className="bg-accent-2/5 px-4 py-3"><ExplainRegression eventId={e.id} /></td></tr>
                        )}
                      </Fragment>
                    ))}
                  </tbody>
                </table>
              </div>
            </Busy>
          )}
          {canRevert && <RevertBar count={picked.size} onClear={() => setPicked(new Set())} onRevert={() => setRevert([...picked])} />}
        </div>
        {revert && <RevertModal eventIds={revert} onClose={() => setRevert(null)} onDone={() => setPicked(new Set())} />}
      </Card>
    </div>
  );
}

function Kpis({ s }: { s: RegressionSummary | undefined }) {
  const { t, locale } = useI18n();
  const pct = (x: number | null | undefined) => fmtPct(x ?? null, locale);
  const hours = (h: number | null | undefined) => (h === null || h === undefined ? "—"
    : h >= 48 ? t("insights.days", { n: fmtNumber(h / 24, locale, 1) }) : `${fmtNumber(h, locale, 1)} h`);
  const share = s?.share;
  return (
    <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
      <StatCard label={t("insights.reg.kpi.open")} value={s ? fmtNumber(s.open, locale) : "—"} tone="warn" icon={<Clock className="h-4 w-4" />}
        hint={s ? t("insights.reg.kpi.openHint", { old: fmtNumber(s.open_over_30d, locale), waived: fmtNumber(s.open_waived, locale) }) : undefined} />
      <StatCard label={t("insights.reg.kpi.new")} value={s ? fmtNumber(s.new, locale) : "—"} tone="bad" icon={<AlertOctagon className="h-4 w-4" />}
        hint={t("insights.reg.kpi.newHint")} />
      <StatCard label={t("insights.reg.kpi.closed")} value={s ? fmtNumber(s.closed, locale) : "—"} tone="ok" icon={<CheckCircle2 className="h-4 w-4" />}
        hint={s ? t("insights.reg.kpi.closedHint", { fixed: fmtNumber(s.closed_by_cause.fixed + s.closed_by_cause.remediated, locale),
          rescored: fmtNumber(s.closed_by_cause.rescored, locale), deleted: fmtNumber(s.closed_by_cause.deleted, locale) }) : undefined} />
      <StatCard label={t("insights.reg.kpi.mttr")} value={hours(s?.mttr_hours_median)} tone="info" icon={<Timer className="h-4 w-4" />}
        hint={s ? t("insights.reg.kpi.mttrHint", { mean: hours(s.mttr_hours_mean) }) : undefined} />
      <StatCard label={t("insights.reg.kpi.tagrail")} value={pct(share?.tagrail)} tone="accent" icon={<Sparkles className="h-4 w-4" />}
        hint={share ? (
          <>
            <span className="mb-1.5 flex h-1.5 overflow-hidden rounded-full bg-panel-2" role="img" aria-label={t("insights.reg.kpi.shareBar")}>
              <span className="bg-accent" style={{ width: `${share.tagrail ?? 0}%` }} />
              <span className="bg-ok" style={{ width: `${share.owners ?? 0}%` }} />
              <span className="bg-fg-3/40" style={{ width: `${share.unknown ?? 0}%` }} />
            </span>
            {t("insights.reg.kpi.tagrailHint", { tagrail: pct(share.tagrail), owners: pct(share.owners), unknown: pct(share.unknown) })}
          </>
        ) : undefined} />
    </div>
  );
}

function Row({ e, canRevert, picked, onPick, onOpen, onActor, onRevert, onExplain }: {
  e: RegressionRow; canRevert: boolean; picked: boolean; onPick: () => void; onOpen: () => void; onActor: (a: string) => void;
  onRevert: () => void; onExplain: () => void;
}) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const d = e.detail as { reason?: string; removed_keys?: string[]; changed_keys?: string[]; new_violations?: string[]; violations?: string[]; reverted_keys?: string[] };
  const open = e.status === "open";
  const touched = new Set([...(d.removed_keys ?? []), ...(d.changed_keys ?? [])]);
  const violations = (d.new_violations ?? d.violations ?? []).filter((k) => !touched.has(k));
  const c = e.closure;
  const b = e.badges;
  const days = fmtNumber(Math.floor(e.days ?? 0), locale);
  return (
    <tr className="cursor-pointer hover:bg-panel-2/40" onClick={onOpen}>
      {canRevert && (
        <td className="px-4 py-3" onClick={(ev) => ev.stopPropagation()}>
          <input type="checkbox" className="accent-[rgb(var(--accent))]" checked={picked} onChange={onPick} disabled={!e.revertable || !open}
            aria-label={t("remediation.revert.select", { name: e.resource?.name || shortArn(e.resource?.arn ?? "") })} />
        </td>
      )}
      <td className="px-4 py-3">
        <Badge tone={open ? "warn" : "ok"} dot>{t("insights.reg.statusAge", { status: t(`insights.reg.status.${e.status}` as TKey), n: days })}</Badge>
        <div className="mt-1 flex flex-wrap gap-1">
          {b.partial && <Badge tone="info">{t("insights.reg.badge.partial")}</Badge>}
          {b.waived && <Badge>{t("insights.reg.badge.waived")}</Badge>}
          {b.reopened > 0 && <Badge tone="bad">{t("insights.reg.badge.reopened", { n: b.reopened })}</Badge>}
          {b.recurrent > 1 && <Badge tone="violet">{t("insights.reg.badge.recurrent", { n: b.recurrent })}</Badge>}
          {b.stale && <Badge>{t("insights.reg.badge.stale")}</Badge>}
        </div>
      </td>
      <td className="whitespace-nowrap px-4 py-3 text-xs text-fg-2" title={fmtDate(e.at, locale)}>{fmtRelative(e.at, locale)}</td>
      <td className="max-w-[260px] px-4 py-3">
        <div className="flex items-center gap-2">
          <span className="truncate font-medium">{e.resource?.name || shortArn(e.resource?.arn ?? "")}</span>
          <RestoreBadge info={e} />
        </div>
        <div className="truncate font-mono text-2xs text-fg-3">{e.resource?.resource_type} · {e.resource?.region}{e.account_name ? ` · ${e.account_name}` : ""}</div>
      </td>
      <td className="min-w-[220px] px-4 py-3 text-xs">
        <div className="text-fg-2">
          {d.reason === "tagrail_fix_reverted" ? <Badge tone="bad">{t("insights.reg.badge.reverted")}</Badge> : t(`insights.reason.${d.reason ?? "tags_changed"}` as TKey)}
        </div>
        <div className="mt-1 flex flex-wrap gap-1">
          {(d.removed_keys ?? []).map((k) => <span key={`r-${k}`} className="rounded bg-bad/10 px-1 font-mono text-2xs text-bad">−{k}</span>)}
          {(d.changed_keys ?? []).map((k) => <span key={`c-${k}`} className="rounded bg-warn/10 px-1 font-mono text-2xs text-warn">~{k}</span>)}
          {violations.slice(0, 4).map((k) => <span key={`v-${k}`} className={cn("rounded px-1 font-mono text-2xs", d.reverted_keys?.includes(k) ? "bg-bad/15 text-bad ring-1 ring-bad/40" : "bg-panel-2 text-fg-2")}>{k}</span>)}
        </div>
      </td>
      <td className="px-4 py-3 text-xs" onClick={(ev) => { if (e.actor) { ev.stopPropagation(); onActor(e.actor); } }}>
        {e.actor ? <span className="cursor-pointer text-fg hover:text-accent">{e.actor}</span> : <span className="text-fg-3">{t("command.unattributed")}</span>}
        {e.tool && <div className="mt-1"><Badge><Wrench className="h-3 w-3" /> {e.tool}</Badge></div>}
      </td>
      <td className="px-4 py-3 text-xs">
        {!c ? <span className="text-fg-3">—</span> : (
          <div>
            <div className="text-fg-2" title={fmtDate(c.at, locale)}>{fmtRelative(c.at, locale)} · {t(`insights.reg.cause.${c.cause}` as TKey)}</div>
            <div className="mt-1 flex flex-wrap items-center gap-1">
              {c.closer === "pending" ? (
                <span className="inline-flex items-center gap-1 text-fg-3"><Loader2 className="h-3 w-3 animate-spin" aria-label={t("insights.reg.pendingAria")} />{t("insights.reg.closer.pending")}</span>
              ) : (
                <Badge tone={c.closer === "agent" || c.closer === "tagrail_user" ? "accent" : OWNER_TOOLS.includes(c.closer) ? "ok" : "neutral"}>
                  {t(`insights.reg.closer.${c.closer}` as TKey)}
                </Badge>
              )}
              {c.actor && c.closer !== "pending" && <span className="max-w-[200px] truncate text-fg-3" title={c.actor}>{c.actor}</span>}
              {c.tool && c.tool !== "tagrail" && <Badge><Wrench className="h-3 w-3" /> {c.tool}</Badge>}
            </div>
          </div>
        )}
      </td>
      {(canRevert || can("assistant:use")) && (
        <td className="whitespace-nowrap px-4 py-3 text-right" onClick={(ev) => ev.stopPropagation()}>
          <span className="inline-flex gap-1.5">
            {canRevert && open && e.revertable && e.restore?.state !== "restored" && <Button size="xs" variant="secondary" icon={<History className="h-3.5 w-3.5" />} onClick={onRevert}>{t("remediation.revert.button")}</Button>}
            {can("assistant:use") && <AiButton size="xs" variant="aiSoft" onClick={onExplain}>{t("ai.explain.button")}</AiButton>}
          </span>
        </td>
      )}
    </tr>
  );
}

function ExplainRegression({ eventId }: { eventId: string }) {
  const { t, locale } = useI18n();
  const toast = useToast();
  const s = useAiStream();
  const { start } = s;
  useEffect(() => {
    const id = setTimeout(() => void start(`/api/ai/regressions/${eventId}/explain`, { lang: locale }), 0);
    return () => clearTimeout(id);
  }, [eventId, locale, start]);
  const streaming = s.status === "streaming";
  return (
    <div aria-live="polite">
      <div className="mb-1.5 flex items-center gap-1.5 text-2xs font-medium text-accent-2"><Sparkles className="h-3.5 w-3.5" /> {t("ai.explain.title")}</div>
      {s.error ? <p className="text-xs text-bad">{s.error.detail}</p> : (
        <Markdown text={s.text} className="text-xs text-fg-2" cursor={<StreamCursor active={streaming} />} />
      )}
      {s.status === "done" && (
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <Button size="xs" variant="ghost" icon={<Copy className="h-3.5 w-3.5" />} onClick={() => { void navigator.clipboard.writeText(s.text); toast.push(t("common.copied"), "ok"); }}>
            {t("ai.explain.copy")}
          </Button>
          <AiDisclaimer />
          <TokenChip usage={s.usage} truncated={s.truncated} className="ml-auto" />
        </div>
      )}
    </div>
  );
}
