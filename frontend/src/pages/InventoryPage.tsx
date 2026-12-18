import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Boxes, Building2, Code2, Fingerprint, Globe, History, Layers3, Pencil, Plus, RefreshCw, ShieldOff, Sparkles,
  Tag as TagIcon, Trash2, Wand2,
} from "lucide-react";
import { useCallback, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { FilterBar } from "../components/filters/FilterBar";
import type { FilterField, FilterValue } from "../components/filters/types";
import { AiButton } from "../components/ai/kit";
import { AnalyzeModal } from "../components/ai/AnalyzeModal";
import { ExportMenu } from "../components/reports/ExportMenu";
import { SuggestionsPanel } from "../components/ai/SuggestionsPanel";
import { Badge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { MiniBar } from "../components/ui/Charts";
import { Field, Input, Textarea } from "../components/ui/Field";
import { PageHeader, Pagination, Th } from "../components/ui/Layout";
import { Drawer, Modal } from "../components/ui/Modal";
import { Busy, EmptyState, ErrorState, LoadingBlock } from "../components/ui/States";
import { IacBadge } from "../components/ui/IacBadge";
import { Tabs } from "../components/ui/Tabs";
import { ChangeList, TagList } from "../components/ui/Tags";
import { useI18n, type TKey } from "../i18n";
import { api, type Resource, type ResourceQuery } from "../lib/api";
import { useAiScreen } from "../lib/ai-context";
import { useAuth } from "../lib/auth-context";
import { cn } from "../lib/cn";
import { fmtDate, fmtNumber, fmtRelative, shortArn } from "../lib/format";
import { errMsg, useToast } from "../lib/toast-context";
import { eventTone, proposalTone, severityTone } from "../lib/tones";
import { list, str, useUrlFilters } from "../lib/useUrlFilters";
import { WaiversDrawer } from "./inventory/WaiversDrawer";

const RESET_ON_FILTER = ["resource"];

const LIMIT = 50;
const FILTERS = {
  search: str(), compliant: str(), account_id: list(), resource_type: list(), service: list(), region: list(),
  violated_key: list(), managed_by: list(), waived: str(), sort: str("score"),
};
const asArr = (v: FilterValue) => (Array.isArray(v) ? v : []);

export default function InventoryPage() {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const resetPage = useCallback(() => { setOffset(0); setSelected(new Set()); }, []);
  const f = useUrlFilters(FILTERS, { onChange: resetPage, resetOnChange: RESET_ON_FILTER });
  const v = f.values;

  const filterQuery: ResourceQuery = useMemo(() => ({
    search: (v.search as string) || undefined,
    account_id: asArr(v.account_id), resource_type: asArr(v.resource_type), service: asArr(v.service), region: asArr(v.region),
    violated_key: asArr(v.violated_key), managed_by: asArr(v.managed_by),
    compliant: v.compliant ? v.compliant === "true" : undefined,
    // Exempted resources are out of the compliance scope: hidden unless asked for, like in the KPIs.
    waived: v.waived === "all" ? undefined : v.waived === "only",
  }), [v]);
  const query: ResourceQuery = useMemo(() => ({ ...filterQuery, sort: v.sort as string, offset, limit: LIMIT }), [filterQuery, v.sort, offset]);

  const setFilter = (k: "resource", id: string) => {
    const next = new URLSearchParams(params);
    if (id) next.set(k, id);
    else next.delete(k);
    setParams(next, { replace: true });
  };

  const facets = useQuery({ queryKey: ["facets", filterQuery], queryFn: () => api.inventory.facets(filterQuery), placeholderData: (p) => p });
  const list = useQuery({ queryKey: ["resources", query], queryFn: () => api.inventory.list(query), placeholderData: (p) => p });
  const openId = params.get("resource");
  const [analyze, setAnalyze] = useState<{ scope: { resource_ids?: string[]; filter?: Record<string, string | string[]> }; chips: string[] } | null>(null);
  const [waiversOpen, setWaiversOpen] = useState(() => params.get("exemptions") === "1");
  const waivers = useQuery({ queryKey: ["waivers", ""], queryFn: () => api.inventory.waivers() });

  const items = list.data?.items ?? [];
  const allChecked = items.length > 0 && items.every((r) => selected.has(r.id));
  const filterBody: Record<string, string | string[]> = {
    search: (v.search as string) ?? "", account_id: asArr(v.account_id), region: asArr(v.region), service: asArr(v.service),
    resource_type: asArr(v.resource_type), violated_key: asArr(v.violated_key),
  };
  const accountLabel = (id: string) => facets.data?.accounts.find((a) => a.value === id)?.label ?? id;
  const filterChips = Object.entries(filterBody).filter(([, x]) => x.length).map(([k, x]) =>
    k === "account_id" ? (x as string[]).map(accountLabel).join(", ") : `${k}=${Array.isArray(x) ? x.join("|") : x}`);
  useAiScreen({ filters: filterChips.join(", "), resource: openId });
  const nonCompliantTotal = v.compliant === "false" || asArr(v.violated_key).length ? list.data?.total : undefined;
  const opts = (xs: { value: string; count: number; label?: string }[] | undefined) => (xs ?? []).map((x) => ({ value: x.value, label: x.label, count: x.count }));
  const fields: FilterField[] = [
    { key: "account_id", label: t("filters.f.account"), icon: <Building2 />, type: "select", multi: true, pinned: true, options: opts(facets.data?.accounts) },
    { key: "resource_type", label: t("filters.f.type"), icon: <Boxes />, type: "select", multi: true, pinned: true, mono: true, options: opts(facets.data?.resource_types) },
    { key: "violated_key", label: t("filters.f.failingTag"), icon: <TagIcon />, type: "select", multi: true, mono: true,
      options: facets.data?.violated_keys ? opts(facets.data.violated_keys) : (facets.data?.dimensions ?? []).map((d) => ({ value: d })) },
    { key: "service", label: t("filters.f.service"), icon: <Layers3 />, type: "select", multi: true, mono: true, options: opts(facets.data?.services) },
    { key: "region", label: t("filters.f.region"), icon: <Globe />, type: "select", multi: true, mono: true, options: opts(facets.data?.regions) },
    { key: "managed_by", label: t("filters.f.iac"), icon: <Code2 />, type: "select", multi: true,
      options: (["iac", "manual", "unknown"] as const).map((m) => ({ value: m, label: t(`iac.${m}` as TKey), count: facets.data?.managed_by?.find((x) => x.value === m)?.count ?? 0 })) },
    { key: "waived", label: t("filters.f.waived"), icon: <ShieldOff />, type: "tristate", default: "",
      options: [{ value: "", label: t("inventory.waivedHide") }, { value: "all", label: t("inventory.waivedAll") }, { value: "only", label: t("inventory.waivedOnly") }] },
  ];

  return (
    <div>
      <PageHeader
        icon={<Layers3 />}
        title={t("inventory.title")}
        subtitle={t("inventory.subtitle", { n: fmtNumber(list.data?.total, locale) })}
        actions={
          <>
            <Button size="sm" variant="secondary" icon={<ShieldOff className="h-4 w-4" />} onClick={() => setWaiversOpen(true)}>
              {t("waivers.button", { n: fmtNumber(waivers.data?.total ?? 0, locale) })}
            </Button>
            <ExportMenu onCsv={() => api.inventory.exportCsv({ ...query, offset: undefined, limit: undefined })}
              scope={{ accountIds: asArr(v.account_id), resourceTypes: asArr(v.resource_type), accountLabels: asArr(v.account_id).map(accountLabel) }}
              otherFilters={!!(v.search || v.compliant || v.waived || ([v.service, v.region, v.violated_key, v.managed_by] as const).some((x) => asArr(x).length))} />
            {can("remediation:propose") && (
              <AiButton size="sm" requireLlm={false} onClick={() => setAnalyze({ scope: { filter: filterBody }, chips: filterChips })}>
                {nonCompliantTotal !== undefined
                  ? t("ai.analyze.filteredN", { n: fmtNumber(nonCompliantTotal, locale) })
                  : t("ai.analyze.filtered")}
              </AiButton>
            )}
          </>
        }
      />

      <FilterBar className="mb-4" fields={fields} values={v} onChange={(k, x) => f.set(k as keyof typeof FILTERS, x)} onClear={() => f.clear(["sort"])}
        search={{ value: v.search as string, onChange: (x) => f.set("search", x), placeholder: t("filters.searchResources") }}
        quick={{ value: v.compliant as string, onChange: (x) => f.set("compliant", x), options: [
          { value: "", label: t("inventory.allStatus") }, { value: "false", label: t("inventory.nonCompliant") }, { value: "true", label: t("inventory.compliant") }] }}
        sort={{ value: v.sort as string, onChange: (x) => f.set("sort", x),
          options: (["score", "-score", "name", "type", "changed", "seen"] as const).map((s) => ({ value: s, label: t(`inventory.sort.${s}` as TKey) })) }}
        total={list.data?.total} totalLabel={(n) => t("filters.resources", { n })} fetching={list.isFetching}
        actions={selected.size > 0 && can("remediation:propose") ? (
          <div className="flex items-center gap-2 rounded-full bg-accent-2/10 py-0.5 pl-3 pr-1 text-xs text-accent-2">
            {t("inventory.selected", { n: selected.size })}
            <AiButton size="xs" requireLlm={false} icon={<Sparkles className="h-3.5 w-3.5" />}
              onClick={() => setAnalyze({ scope: { resource_ids: [...selected] }, chips: [] })}>
              {t("ai.analyze.selection", { n: selected.size })}
            </AiButton>
          </div>
        ) : undefined} />

      <Card className="overflow-hidden">
        {list.isError ? (
          <ErrorState error={list.error} onRetry={() => list.refetch()} retryLabel={t("common.retry")} />
        ) : list.isPending ? (
          <LoadingBlock rows={8} />
        ) : items.length === 0 ? (
          <EmptyState icon={<Layers3 />} title={t("inventory.emptyTitle")} description={t("inventory.emptyText")} />
        ) : (
          <Busy busy={list.isFetching && !list.isPending}>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-b border-line bg-panel-2/40">
                <tr>
                  <th className="w-10 px-4">
                    <input type="checkbox" aria-label="select all" checked={allChecked} onChange={() => setSelected(allChecked ? new Set() : new Set(items.map((r) => r.id)))} className="accent-[rgb(var(--accent))]" />
                  </th>
                  <Th>{t("inventory.colResource")}</Th>
                  <Th>{t("inventory.colScope")}</Th>
                  <Th>{t("inventory.colScore")}</Th>
                  <Th>{t("inventory.colViolations")}</Th>
                  <Th>{t("inventory.colLastActor")}</Th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {items.map((r) => (
                  <tr key={r.id} className="cursor-pointer transition hover:bg-panel-2/50" onClick={() => setFilter("resource", r.id)}>
                    <td className="px-4" onClick={(e) => e.stopPropagation()}>
                      <input
                        type="checkbox"
                        aria-label="select"
                        checked={selected.has(r.id)}
                        onChange={() => setSelected((s) => { const n = new Set(s); if (n.has(r.id)) n.delete(r.id); else n.add(r.id); return n; })}
                        className="accent-[rgb(var(--accent))]"
                      />
                    </td>
                    <td className="max-w-[340px] px-4 py-3">
                      <div className="flex items-center gap-2">
                        <span className="truncate font-medium">{r.name || r.resource_id}</span>
                        {r.waived && <Badge tone="violet">{t("inventory.waived")}</Badge>}
                        <IacBadge managedBy={r.managed_by} tool={r.iac_tool} />
                      </div>
                      <div className="truncate font-mono text-2xs text-fg-3">{r.resource_type} · {shortArn(r.arn)}</div>
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-xs text-fg-2">
                      <div>{r.account_name ?? r.aws_account_id ?? "—"}</div>
                      <div className="text-2xs text-fg-3">{r.region || "global"}</div>
                    </td>
                    <td className="px-4 py-3"><MiniBar value={r.score} /></td>
                    <td className="px-4 py-3">
                      {r.compliant ? (
                        <div className="flex items-center gap-1.5">
                          <Badge tone="ok" dot>{t("inventory.compliant")}</Badge>
                          {(r.warnings?.length ?? 0) > 0 && (
                            <span className="rounded bg-warn/10 px-1.5 py-0.5 text-2xs text-warn" title={t("inventory.warnings")}>
                              {t("inventory.warningsN", { n: r.warnings.length })}
                            </span>
                          )}
                        </div>
                      ) : (
                        <div className="flex min-w-[220px] max-w-[320px] flex-wrap gap-1">
                          {[...new Set(r.violations.map((v) => v.key))].slice(0, 4).map((k) => (
                            <span key={k} className="rounded bg-bad/10 px-1.5 py-0.5 font-mono text-2xs text-bad">{k}</span>
                          ))}
                          {new Set(r.violations.map((v) => v.key)).size > 4 && <span className="text-2xs text-fg-3">+{new Set(r.violations.map((v) => v.key)).size - 4}</span>}
                        </div>
                      )}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-xs">
                      {r.last_actor ? (
                        <>
                          <div className="max-w-[180px] truncate text-fg-2">{r.last_actor}</div>
                          <div className="text-2xs text-fg-3">{r.last_actor_tool}</div>
                        </>
                      ) : (
                        <span className="text-fg-3">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          </Busy>
        )}
        <Pagination offset={offset} limit={LIMIT} total={list.data?.total ?? 0} onChange={setOffset} />
      </Card>

      {waiversOpen && <WaiversDrawer initialAccount={params.get("exemptions") ? params.get("account_id") ?? "" : ""}
        onClose={() => { setWaiversOpen(false); if (params.get("exemptions")) { const n = new URLSearchParams(params); n.delete("exemptions"); setParams(n, { replace: true }); } }}
        onOpenResource={(id) => setFilter("resource", id)} />}
      {openId && <ResourceDrawer id={openId} onClose={() => setFilter("resource", "")} />}
      {analyze && <AnalyzeModal open onClose={() => { setAnalyze(null); setSelected(new Set()); }} scope={analyze.scope} chips={analyze.chips} />}
    </div>
  );
}

function ResourceDrawer({ id, onClose }: { id: string; onClose: () => void }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [tab, setTab] = useState<"overview" | "suggestions" | "timeline" | "forensics" | "proposals">("overview");
  const [editOpen, setEditOpen] = useState(false);
  const [waiveOpen, setWaiveOpen] = useState(false);
  const q = useQuery({ queryKey: ["resource", id], queryFn: () => api.inventory.get(id) });
  const forensics = useMutation({ mutationFn: () => api.inventory.attribution(id), onError: (e) => toast.push(errMsg(e), "bad") });

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["resource", id] });
    qc.invalidateQueries({ queryKey: ["resources"] });
    qc.invalidateQueries({ queryKey: ["waivers"] });
    qc.invalidateQueries({ queryKey: ["waiver-resources"] });
  };
  const action = useMutation({
    mutationFn: async (kind: "refresh" | "unwaive") => (kind === "refresh" ? api.inventory.refresh(id) : api.inventory.unwaive(id)),
    onSuccess: () => {
      toast.push(t("common.saved"), "ok");
      refresh();
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });

  const r = q.data?.resource;
  const events = q.data?.events ?? [];
  const proposals = q.data?.proposals ?? [];
  return (
    <Drawer
      open
      onClose={onClose}
      width="max-w-3xl"
      title={r ? r.name || r.resource_id : t("common.loading")}
      subtitle={r && <span className="font-mono">{r.arn}</span>}
    >
      {q.isError ? (
        <ErrorState error={q.error} />
      ) : !r ? (
        <LoadingBlock rows={6} />
      ) : (
        <>
          <div className="mb-5 flex flex-wrap items-center gap-2">
            <Badge tone={r.compliant ? "ok" : "bad"} dot>{r.compliant ? t("inventory.compliant") : t("inventory.nonCompliant")}</Badge>
            <Badge>{r.resource_type}</Badge>
            <Badge>{r.account_name ?? r.aws_account_id}</Badge>
            <Badge>{r.region || "global"}</Badge>
            <Badge tone="accent">{t("inventory.scoreN", { n: r.score })}</Badge>
            <IacBadge managedBy={r.managed_by} tool={r.iac_tool} />
            {r.waived && <Badge tone="violet">{t("inventory.waivedUntil", { by: r.waiver_by ?? "?", until: r.waiver_until ? fmtDate(r.waiver_until, locale, false) : "∞" })}</Badge>}
          </div>

          {r.managed_by === "iac" && (!r.compliant || (r.warnings?.length ?? 0) > 0) && (
            <div className="mb-5 flex flex-wrap items-center gap-2 rounded-xl border border-accent/30 bg-accent/5 px-3 py-2 text-xs text-fg-2">
              <Code2 className="h-4 w-4 shrink-0 text-accent" />
              <span className="flex-1">{t("iac.fixHint", { tool: r.iac_tool || t("iac.iac") })}</span>
              {r.iac_source && /^https?:\/\//i.test(r.iac_source) && (
                <a href={r.iac_source} target="_blank" rel="noopener noreferrer" className="font-medium text-accent hover:underline">{t("iac.openRepo")}</a>
              )}
            </div>
          )}

          <div className="mb-5 flex flex-wrap gap-2">
            {can("remediation:propose") && !r.compliant && (
              <AiButton size="sm" requireLlm={false} onClick={() => setTab("suggestions")}>{t("ai.suggest.run")}</AiButton>
            )}
            {can("remediation:propose") && <Button size="sm" variant="secondary" icon={<Pencil className="h-4 w-4" />} onClick={() => setEditOpen(true)}>{t("inventory.editTags")}</Button>}
            {can("inventory:scan") && <Button size="sm" variant="ghost" icon={<RefreshCw className="h-4 w-4" />} loading={action.isPending && action.variables === "refresh"} onClick={() => action.mutate("refresh")}>{t("inventory.refresh")}</Button>}
            {can("inventory:waive") && (r.waived
              ? <Button size="sm" variant="ghost" onClick={() => action.mutate("unwaive")}>{t("inventory.unwaive")}</Button>
              : <Button size="sm" variant="ghost" icon={<ShieldOff className="h-4 w-4" />} onClick={() => setWaiveOpen(true)}>{t("inventory.waive")}</Button>)}
          </div>

          <Tabs
            value={tab}
            onChange={setTab}
            className="mb-5"
            tabs={[
              { value: "overview", label: t("inventory.tabOverview") },
              ...(can("remediation:propose") ? [{ value: "suggestions" as const, label: t("ai.suggest.tab"),
                count: r.compliant ? undefined : new Set(r.violations.map((v) => v.key)).size }] : []),
              { value: "timeline", label: t("inventory.tabTimeline"), count: events.length },
              { value: "forensics", label: t("inventory.tabForensics") },
              { value: "proposals", label: t("inventory.tabProposals"), count: proposals.length },
            ]}
          />

          {tab === "overview" && (
            <div className="space-y-6">
              {r.violations.length > 0 && (
                <div>
                  <div className="label mb-2">{t("inventory.violations")}</div>
                  <ul className="space-y-2">
                    {r.violations.map((v, i) => (
                      <li key={i} className="rounded-xl border border-line bg-panel-2/40 p-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge tone={severityTone(v.severity)}>{t(`severity.${v.severity}` as TKey)}</Badge>
                          <span className="font-mono text-xs font-semibold">{v.key}</span>
                          <span className="text-2xs text-fg-3">{t(`violation.${v.code}` as TKey)}</span>
                        </div>
                        <p className="mt-1.5 text-xs text-fg-2">{v.message}</p>
                        {v.fix && <p className="mt-1 text-xs text-ok">{t("inventory.suggestedFix", { value: v.fix })}</p>}
                        {!v.fix && v.expected && v.expected.length > 0 && (
                          <p className="mt-1 truncate text-2xs text-fg-3">{t("inventory.expected")}: {v.expected.slice(0, 8).join(", ")}</p>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {(r.warnings?.length ?? 0) > 0 && (
                <div>
                  <div className="label mb-1">{t("inventory.warnings")}</div>
                  <p className="mb-2 text-2xs text-fg-3">{t("inventory.warningsHint")}</p>
                  <ul className="space-y-2">
                    {r.warnings.map((v, i) => (
                      <li key={i} className="rounded-xl border border-warn/25 bg-warn/5 p-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-xs font-semibold">{v.key}</span>
                          <span className="text-2xs text-fg-3">{t(`violation.${v.code}` as TKey)}</span>
                          {v.current && <span className="font-mono text-2xs text-warn">{v.current}</span>}
                        </div>
                        {v.fix && <p className="mt-1 text-xs text-ok">{t("inventory.suggestedFix", { value: v.fix })}</p>}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              <div>
                <div className="label mb-2">{t("inventory.tags", { n: Object.keys(r.tags).length })}</div>
                {Object.keys(r.tags).length ? <TagList tags={r.tags} highlight={r.violations.map((v) => v.current ?? v.key)} hidePrefixes={[]} /> : <p className="text-xs text-fg-3">{t("inventory.noTags")}</p>}
              </div>
              <dl className="grid grid-cols-2 gap-3 text-xs">
                {([["inventory.firstSeen", r.first_seen_at], ["inventory.lastSeen", r.last_seen_at], ["inventory.statusChanged", r.status_changed_at]] as [TKey, string | null][]).map(([k, v]) => (
                  <div key={k} className="rounded-lg bg-panel-2/40 p-3"><dt className="text-fg-3">{t(k)}</dt><dd className="mt-1">{fmtDate(v, locale)}</dd></div>
                ))}
                <div className="rounded-lg bg-panel-2/40 p-3"><dt className="text-fg-3">{t("inventory.lastActor")}</dt><dd className="mt-1 truncate">{r.last_actor ? `${r.last_actor} (${r.last_actor_tool})` : "—"}</dd></div>
              </dl>
            </div>
          )}

          {tab === "suggestions" && (
            <SuggestionsPanel resource={r} onCreated={() => {
              refresh();
              qc.invalidateQueries({ queryKey: ["remediation-stats"] });
              setTab("proposals");
            }} />
          )}

          {tab === "timeline" && (
            events.length === 0 ? <EmptyState icon={<History />} title={t("inventory.noEvents")} /> : (
              <ol className="relative space-y-4 border-l border-line pl-6">
                {events.map((e) => {
                  const before = e.before ?? {};
                  const after = e.after ?? {};
                  const keys = [...new Set([...Object.keys(before), ...Object.keys(after)])].filter((k) => before[k] !== after[k] && !k.startsWith("aws:"));
                  return (
                    <li key={e.id} className="relative">
                      <span className={cn("absolute -left-[31px] top-1 h-3 w-3 rounded-full border-2 border-bg", { bad: "bg-bad", ok: "bg-ok", info: "bg-info", accent: "bg-accent", violet: "bg-accent-2", neutral: "bg-fg-3", warn: "bg-warn" }[eventTone(e.kind)])} />
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge tone={eventTone(e.kind)}>{t(`events.${e.kind}` as TKey)}</Badge>
                        <span className="text-xs text-fg-3">{fmtDate(e.at, locale)}</span>
                        {e.actor && <span className="text-xs text-fg-2">· {e.actor}{e.tool ? ` (${e.tool})` : ""}</span>}
                      </div>
                      {keys.length > 0 && e.before && e.after && (
                        <ul className="mt-2 space-y-1 font-mono text-2xs">
                          {keys.slice(0, 10).map((k) => (
                            <li key={k}>
                              <span className="text-fg-2">{k}</span>: <span className="text-bad line-through">{before[k] ?? "∅"}</span> → <span className="text-ok">{after[k] ?? "∅"}</span>
                            </li>
                          ))}
                        </ul>
                      )}
                    </li>
                  );
                })}
              </ol>
            )
          )}

          {tab === "forensics" && (
            <div>
              <p className="mb-4 text-sm text-fg-2">{t("inventory.forensicsText")}</p>
              {can("inventory:scan") && (
                <Button size="sm" variant="primary" icon={<Fingerprint className="h-4 w-4" />} loading={forensics.isPending} onClick={() => forensics.mutate()}>
                  {t("inventory.investigate")}
                </Button>
              )}
              {forensics.data && (
                <div className="mt-5 space-y-4">
                  {forensics.data.error && <ErrorState error={forensics.data.error} />}
                  <div className="grid gap-3 sm:grid-cols-2">
                    {([["inventory.creator", forensics.data.creator], ["inventory.lastTagChange", forensics.data.last_tag_change]] as const).map(([label, ev]) => (
                      <div key={label} className="rounded-xl border border-line bg-panel-2/40 p-4">
                        <div className="label">{t(label)}</div>
                        {ev ? (
                          <>
                            <div className="mt-2 font-medium">{ev.actor}</div>
                            <div className="text-xs text-fg-3">{ev.event_name} · {ev.tool} · {fmtDate(ev.event_time, locale)}</div>
                            {ev.changed_keys.length > 0 && <div className="mt-1 font-mono text-2xs text-fg-2">{ev.changed_keys.join(", ")}</div>}
                          </>
                        ) : <div className="mt-2 text-xs text-fg-3">{t("inventory.notFound")}</div>}
                      </div>
                    ))}
                  </div>
                  {forensics.data.events.length > 0 && (
                    <table className="w-full text-xs">
                      <tbody className="divide-y divide-line">
                        {forensics.data.events.map((ev, i) => (
                          <tr key={i}>
                            <td className="py-2 pr-3 text-fg-3">{fmtRelative(ev.event_time, locale)}</td>
                            <td className="py-2 pr-3 font-mono">{ev.event_name}</td>
                            <td className="py-2 pr-3">{ev.actor}</td>
                            <td className="py-2"><Badge>{ev.tool}</Badge></td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              )}
            </div>
          )}

          {tab === "proposals" && (
            proposals.length === 0 ? <EmptyState icon={<Wand2 />} title={t("inventory.noProposals")} /> : (
              <ul className="space-y-3">
                {proposals.map((p) => (
                  <li key={p.id} className="rounded-xl border border-line bg-panel-2/40 p-4">
                    <div className="mb-3 flex flex-wrap items-center gap-2">
                      <Badge tone={proposalTone(p.status)} dot>{t(`proposalStatus.${p.status}` as TKey)}</Badge>
                      <span className="text-xs text-fg-3">{fmtRelative(p.created_at, locale)} · {p.created_by}</span>
                    </div>
                    <ChangeList changes={p.changes} />
                    {p.error && <p className="mt-2 text-xs text-bad">{p.error}</p>}
                  </li>
                ))}
              </ul>
            )
          )}

          <TagEditor open={editOpen} onClose={() => setEditOpen(false)} resource={r} onDone={() => { refresh(); setTab("proposals"); }} />
          <WaiveModal open={waiveOpen} onClose={() => setWaiveOpen(false)} id={r.id} onDone={refresh} />
        </>
      )}
    </Drawer>
  );
}

function TagEditor({ open, onClose, resource, onDone }: { open: boolean; onClose: () => void; resource: Resource; onDone: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const initial = () => {
    const keys = [...new Set(resource.violations.map((v) => v.key))];
    return keys.map((k) => ({ key: k, value: resource.violations.find((v) => v.key === k && v.fix)?.fix ?? resource.tags[k] ?? "", remove: false }));
  };
  const [rows, setRows] = useState(initial);
  const [lastOpen, setLastOpen] = useState(open);
  if (open !== lastOpen) {
    setLastOpen(open);
    if (open) setRows(initial());
  }
  const hints = Object.fromEntries(resource.violations.map((v) => [v.key, v.expected ?? []]));
  const save = useMutation({
    mutationFn: () =>
      api.remediation.manual(
        resource.id,
        rows.filter((r) => r.key.trim()).map((r) => (r.remove ? { op: "remove" as const, key: r.key.trim() } : { op: "set" as const, key: r.key.trim(), to: r.value.trim() })),
      ),
    onSuccess: () => {
      toast.push(t("inventory.manualCreated"), "ok");
      onClose();
      onDone();
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  return (
    <Modal
      open={open}
      onClose={onClose}
      size="lg"
      title={t("inventory.editTags")}
      subtitle={t("inventory.editTagsHint")}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" loading={save.isPending} disabled={!rows.some((r) => r.key.trim())} onClick={() => save.mutate()}>{t("inventory.createProposal")}</Button>
        </>
      }
    >
      <div className="space-y-2">
        {rows.map((row, i) => (
          <div key={i} className="grid grid-cols-[1fr,1.4fr,auto,auto] items-center gap-2">
            <Input className="font-mono text-xs" value={row.key} placeholder="Key" onChange={(e) => setRows((rs) => rs.map((x, j) => (j === i ? { ...x, key: e.target.value } : x)))} />
            <Input
              className="font-mono text-xs"
              list={`hints-${i}`}
              value={row.value}
              disabled={row.remove}
              placeholder="Value"
              onChange={(e) => setRows((rs) => rs.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)))}
            />
            <datalist id={`hints-${i}`}>{(hints[row.key] ?? []).map((h) => <option key={h} value={h} />)}</datalist>
            <label className="flex items-center gap-1 text-2xs text-fg-3">
              <input type="checkbox" checked={row.remove} onChange={(e) => setRows((rs) => rs.map((x, j) => (j === i ? { ...x, remove: e.target.checked } : x)))} />
              {t("inventory.remove")}
            </label>
            <Button size="xs" variant="ghost" aria-label="delete" icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => setRows((rs) => rs.filter((_, j) => j !== i))} />
          </div>
        ))}
        <Button size="sm" variant="ghost" icon={<Plus className="h-4 w-4" />} onClick={() => setRows((rs) => [...rs, { key: "", value: "", remove: false }])}>{t("inventory.addTag")}</Button>
      </div>
    </Modal>
  );
}

function WaiveModal({ open, onClose, id, onDone }: { open: boolean; onClose: () => void; id: string; onDone: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const [reason, setReason] = useState("");
  const [until, setUntil] = useState("");
  const save = useMutation({
    mutationFn: () => api.inventory.waive(id, reason, until ? new Date(until).toISOString() : undefined),
    onSuccess: () => {
      toast.push(t("common.saved"), "ok");
      onClose();
      onDone();
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  return (
    <Modal
      open={open}
      onClose={onClose}
      size="sm"
      title={t("inventory.waive")}
      subtitle={t("inventory.waiveHint")}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" loading={save.isPending} disabled={reason.trim().length < 3} onClick={() => save.mutate()}>{t("common.confirm")}</Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label={t("inventory.waiveReason")}><Textarea value={reason} onChange={(e) => setReason(e.target.value)} maxLength={1000} /></Field>
        <Field label={t("inventory.waiveUntil")} hint={t("inventory.waiveUntilHint")}><Input type="date" value={until} onChange={(e) => setUntil(e.target.value)} /></Field>
      </div>
    </Modal>
  );
}
