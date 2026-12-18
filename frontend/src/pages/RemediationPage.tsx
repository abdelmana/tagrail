import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, Check, CheckCheck, Code2, Gauge, History, Inbox, Layers, Pencil, Play, Plus, Sparkles, Tag as TagIcon, Trash2, Undo2, Wand2, X } from "lucide-react";
import { useCallback, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { FilterBar } from "../components/filters/FilterBar";
import type { FilterField, FilterValue } from "../components/filters/types";
import { AnalyzeModal } from "../components/ai/AnalyzeModal";
import { AiButton, SourceBadge } from "../components/ai/kit";
import { Badge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { Field, Input, Select } from "../components/ui/Field";
import { ConfirmButton, PageHeader, Pagination } from "../components/ui/Layout";
import { Modal } from "../components/ui/Modal";
import { Busy, EmptyState, ErrorState, LoadingBlock, ProgressBar } from "../components/ui/States";
import { IacBadge } from "../components/ui/IacBadge";
import { Tabs } from "../components/ui/Tabs";
import { ChangeList } from "../components/ui/Tags";
import { useI18n, type TKey } from "../i18n";
import { api, type Job, type Proposal, type ProposalStatus } from "../lib/api";
import { useAuth } from "../lib/auth-context";
import { useAiScreen } from "../lib/ai-context";
import { cn } from "../lib/cn";
import { fmtRelative, shortArn } from "../lib/format";
import { errMsg, useToast } from "../lib/toast-context";
import { proposalTone } from "../lib/tones";
import { num, str, useUrlFilters } from "../lib/useUrlFilters";
import { ApplyAllModal, ApplyTracker } from "./remediation/ApplyAll";

const LIMIT = 25;
type StatusTab = ProposalStatus | "all" | "deleted";
const NONE = "__none__";
const SOURCES = ["rule", "skill", "neighbour", "ai", "hybrid", "manual", "regression_revert"] as const;
const FILTERS = {
  status: str("pending"), search: str(), source: str(), min_confidence: num(0), account_id: str(), tag_key: str(), tag_value: str(),
  job: str(), sort: str("recent"),
};

function JobBanner({ job, onDone }: { job: Job; onDone: () => void }) {
  const { t } = useI18n();
  const q = useQuery({
    queryKey: ["job", job.id],
    queryFn: () => api.remediation.job(job.id),
    initialData: job,
    refetchInterval: (s) => (s.state.data?.status === "running" ? 1500 : false),
  });
  const j = q.data;
  const finished = j.status !== "running";
  return (
    <Card className={cn("mb-4 flex items-center gap-4 p-4", j.status === "failed" && "border-bad/40")}>
      <div className="flex-1">
        <div className="flex items-center justify-between text-sm">
          <span className="font-medium">{t(`jobs.${j.kind === "apply" ? "apply" : "generate"}`)}</span>
          <span className="font-mono text-xs text-fg-3">{j.progress}/{j.total}</span>
        </div>
        <ProgressBar className="mt-2" value={j.progress} max={j.total} />
        <div className="mt-1.5 text-xs text-fg-3">{j.message}</div>
      </div>
      {finished && <Button size="sm" variant="secondary" onClick={onDone}>{t("common.close")}</Button>}
    </Card>
  );
}

function LatestAnalysisBanner({ active, onShowOnly }: { active: boolean; onShowOnly: (id: string) => void }) {
  const { t, locale } = useI18n();
  const q = useQuery({ queryKey: ["remediation-latest"], queryFn: api.remediation.latestAnalysis, refetchInterval: 30_000 });
  const a = q.data?.job;
  if (!a) return null;
  const item = (label: string, value: string) => (
    <span><span className="text-fg-3">{label} :</span> <span className="text-fg-1">{value}</span></span>
  );
  const filter = [a.region, a.service, a.search && `« ${a.search} »`].filter(Boolean).join(" · ");
  return (
    <Card className="mb-4 border-accent/30 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Sparkles className="h-4 w-4 text-accent" />
        <span className="text-sm font-medium">{t("remediation.latest.title")}</span>
        <span className="text-xs text-fg-3">
          {t("remediation.latest.by", { when: fmtRelative(a.finished_at, locale), who: a.agent ?? a.created_by })}
        </span>
        {!active && a.pending > 0 && (
          <Button size="xs" variant="secondary" className="ml-auto" onClick={() => onShowOnly(a.id)}>{t("remediation.latest.showOnly")}</Button>
        )}
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
        <Badge tone={a.use_ai ? "violet" : "neutral"}>{a.use_ai ? t("remediation.latest.engineAi") : t("remediation.latest.engineRules")}</Badge>
        {item(t("remediation.latest.accounts"), a.accounts.length ? a.accounts.map((x) => x.name).join(", ") : t("remediation.latest.allAccounts"))}
        {item(t("remediation.latest.keys"), a.keys.length ? a.keys.join(", ") : t("remediation.latest.allKeys"))}
        {a.resource_types.length > 0 && item(t("remediation.latest.types"), a.resource_types.join(", "))}
        {filter && item(t("remediation.latest.filter"), filter)}
        {a.min_confidence != null && item(t("remediation.latest.threshold"), `≥ ${Math.round(a.min_confidence * 100)} %`)}
        {a.skills.length > 0 && item(t("remediation.latest.skills"), a.skills.join(", "))}
      </div>
      <div className="mt-2 text-xs text-fg-2">
        {t("remediation.latest.result", { n: a.pending, total: a.total })}
        {a.superseded > 0 && ` · ${t("remediation.latest.superseded", { n: a.superseded })}`}
      </div>
      {a.pending_other > 0 && <div className="mt-1 text-xs text-warn">{t("remediation.latest.other", { n: a.pending_other })}</div>}
    </Card>
  );
}

export default function RemediationPage() {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const resetPage = useCallback(() => { setOffset(0); setSelected(new Set()); }, []);
  const f = useUrlFilters(FILTERS, { onChange: resetPage });
  const v = f.values;
  const status = v.status as StatusTab;
  const source = v.source as string;
  const search = v.search as string;
  const minConf = v.min_confidence as number;
  const sort = v.sort as string;
  const accountId = v.account_id as string;
  const tagKey = v.tag_key as string;
  const tagValue = v.tag_value as string;
  const jobId = v.job as string;
  const [job, setJob] = useState<Job | null>(null);
  const [editing, setEditing] = useState<Proposal | null>(null);
  const [analyzeOpen, setAnalyzeOpen] = useState(false);
  const [applyAllOpen, setApplyAllOpen] = useState(false);
  const applyJob = params.get("applyJob");
  const setApplyJob = (id: string | null) => setParams((p) => { const n = new URLSearchParams(p); if (id) n.set("applyJob", id); else n.delete("applyJob"); return n; });
  useAiScreen({ filters: [status, source && `source=${source}`, jobId && `job=${jobId.slice(0, 8)}`, tagValue && `${tagKey}=${tagValue}`].filter(Boolean).join(", ") });
  const tax = useQuery({ queryKey: ["taxonomy"], queryFn: api.taxonomy.get, enabled: can("taxonomy:read") });

  const filters = {
    source: source || undefined, search: search || undefined, min_confidence: minConf || undefined, job_id: jobId || undefined,
    account_id: accountId || undefined, tag_key: tagValue ? tagKey : undefined, tag_value: tagValue || undefined,
  };
  const filtered = Object.values(filters).some((x) => x !== undefined);
  const facets = useQuery({
    queryKey: ["remediation-facets", status, filters, tagKey],
    queryFn: () => api.remediation.facets(status, { ...filters, tag_key: tagKey || undefined }),
    placeholderData: (p) => p,
  });
  const stats = useQuery({
    queryKey: ["remediation-stats", filters],
    queryFn: () => api.remediation.stats(filters),
    placeholderData: (p) => p,
  });
  const clearFilters = () => f.clear(["status", "sort"]);
  const q = useQuery({
    queryKey: ["proposals", status, filters, sort, offset],
    queryFn: () => api.remediation.list({ status, ...filters, sort, offset, limit: LIMIT }),
    placeholderData: (p) => p,
  });

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["proposals"] });
    qc.invalidateQueries({ queryKey: ["remediation-stats"] });
    qc.invalidateQueries({ queryKey: ["remediation-facets"] });
    qc.invalidateQueries({ queryKey: ["remediation-latest"] });
    qc.invalidateQueries({ queryKey: ["overview"] });
    qc.invalidateQueries({ queryKey: ["resources"] });
  };

  const act = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "approve" | "reject" | "apply" | "approveApply" | "rollback" }) => {
      if (action === "approve") return api.remediation.approve(id);
      if (action === "reject") return api.remediation.reject(id);
      if (action === "rollback") return api.remediation.rollback(id);
      return api.remediation.apply(id, action === "approveApply");
    },
    onSuccess: (p) => {
      toast.push(t(`remediation.done.${p.status}` as TKey), p.status === "failed" ? "bad" : "ok");
      refresh();
    },
    onError: (e) => {
      toast.push(errMsg(e), "bad");
      refresh();
    },
  });

  const bulk = useMutation({
    mutationFn: (action: "approve" | "reject" | "apply") => api.remediation.bulk([...selected], action),
    onSuccess: (r) => {
      if (r.job?.kind === "apply") setApplyJob(r.job.id);
      else if (r.job) setJob(r.job);
      else toast.push(t("remediation.bulkDone", { n: r.ok ?? 0, e: r.errors?.length ?? 0 }), r.errors?.length ? "info" : "ok");
      setSelected(new Set());
      refresh();
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });

  const items = q.data?.items ?? [];
  const bs = stats.data?.by_status ?? {};
  const toggle = (id: string) => setSelected((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const changeTab = (s: StatusTab) => f.set("status", s);
  const canApplyAll = (status === "pending" || status === "approved") && can("remediation:apply")
    && (status === "approved" || can("remediation:approve")) && (bs[status] ?? 0) > 0;
  const dims = (tax.data?.dimensions ?? []).filter((d) => d.is_active);
  const valueLabel = (x: string) => (x === NONE ? t("remediation.valueNone") : x);
  const chips = [
    accountId && (facets.data?.accounts.find((a) => a.value === accountId)?.label ?? accountId),
    tagValue && `${tagKey} = ${valueLabel(tagValue)}`,
    source && t(`ai.source.${source}` as TKey),
    search && `« ${search} »`,
    jobId && t("remediation.jobFilter", { id: jobId.slice(0, 8) }),
    minConf ? `≥ ${Math.round(minConf * 100)} %` : "",
  ].filter(Boolean) as string[];
  const fields: FilterField[] = [
    { key: "account_id", label: t("filters.f.account"), icon: <Building2 />, type: "select", pinned: true,
      options: (facets.data?.accounts ?? []).map((a) => ({ value: a.value, label: a.label, count: a.count })) },
    { key: "source", label: t("filters.f.source"), icon: <Layers />, type: "select", pinned: true,
      options: SOURCES.map((s) => ({ value: s, label: t(`ai.source.${s}` as TKey), count: stats.data?.by_source[s] ?? 0 })) },
    { key: "min_confidence", label: t("filters.f.confidence"), icon: <Gauge />, type: "range", min: 0, max: 1, step: 0.05,
      presets: [0.5, 0.7, 0.9], format: (n) => t("filters.confidence", { n: Math.round(n * 100) }) },
    { key: "tag_key", label: t("filters.f.tag"), icon: <TagIcon />, type: "select", mono: true, options: dims.map((d) => ({ value: d.key })) },
    { key: "tag_value", label: tagKey ? `${tagKey}` : t("filters.f.value"), icon: <TagIcon />, type: "select", mono: true, hidden: !tagKey, pinned: !!tagKey,
      options: (facets.data?.tag_values ?? []).map((x) => ({ value: x.value, label: valueLabel(x.value), count: x.count,
        hint: x.proposed ? t("remediation.valueProposed", { n: x.proposed }) : undefined })) },
    { key: "job", label: t("filters.f.job"), icon: <Sparkles />, type: "select", hidden: !jobId,
      options: jobId ? [{ value: jobId, label: jobId.slice(0, 8) }] : [] },
  ];
  const setField = (k: string, x: FilterValue) => (k === "tag_key" ? f.setMany({ tag_key: x, tag_value: null }) : f.set(k as keyof typeof FILTERS, x));

  return (
    <div>
      <PageHeader
        icon={<Wand2 />}
        title={t("remediation.title")}
        subtitle={t("remediation.subtitle")}
        actions={
          <>
            <Link to="/app/campaigns"><Button size="sm" variant="ghost" icon={<History className="h-4 w-4" />}>{t("campaigns.open")}</Button></Link>
            <Badge tone={stats.data?.ai_enabled ? "violet" : "neutral"} dot><Sparkles className="h-3 w-3" /> {stats.data?.ai_enabled ? t("remediation.aiOn") : t("remediation.aiOff")}</Badge>
            {can("remediation:propose") && (
              <AiButton size="sm" requireLlm={false} onClick={() => setAnalyzeOpen(true)}>{t("ai.analyze.launchAll")}</AiButton>
            )}
          </>
        }
      />
      {analyzeOpen && <AnalyzeModal open onClose={() => setAnalyzeOpen(false)} scope={{ filter: {} }} chips={[t("ai.analyze.allNonCompliant")]} />}

      {job && <JobBanner job={job} onDone={() => { setJob(null); refresh(); }} />}

      <LatestAnalysisBanner active={!!jobId} onShowOnly={(id) => f.set("job", id)} />

      <Tabs
        value={status}
        onChange={changeTab}
        className="mb-4"
        tabs={(["pending", "approved", "applied", "failed", "rejected", "rolled_back", "deleted", "all"] as StatusTab[]).map((s) => ({
          value: s,
          label: t(s === "all" ? "common.all" : s === "deleted" ? "remediation.tabDeleted" : (`proposalStatus.${s}` as TKey)),
          count: s === "all" ? undefined : bs[s] ?? 0,
        }))}
      />
      {status === "deleted" && <p className="-mt-2 mb-4 text-xs text-fg-3">{t("remediation.deletedHint")}</p>}

      <FilterBar className="mb-3" fields={fields} values={v} onChange={setField} onClear={clearFilters}
        search={{ value: search, onChange: (x) => f.set("search", x), placeholder: t("filters.searchProposals") }}
        sort={{ value: sort, onChange: (x) => f.set("sort", x), options: [
          { value: "recent", label: t("remediation.sortRecent") }, { value: "-confidence", label: t("remediation.sortConfDesc") },
          { value: "confidence", label: t("remediation.sortConfAsc") }] }}
        total={q.data?.total} totalLabel={(n) => t("filters.proposals", { n })} fetching={q.isFetching}
        actions={canApplyAll ? (
          <Button size="sm" variant="primary" icon={<Play className="h-4 w-4" />} title={t("remediation.applyAllHint")} onClick={() => setApplyAllOpen(true)}>
            {t("remediation.applyAll", { n: bs[status] ?? 0 })}
          </Button>
        ) : undefined} />

      {selected.size > 0 && (
        <div className="mb-4 flex flex-wrap items-center gap-2 rounded-xl border border-accent/30 bg-accent/10 px-3 py-1.5 text-xs">
          <span className="text-accent">{t("inventory.selected", { n: selected.size })}</span>
          {items.some((p) => selected.has(p.id) && p.confidence < 0.6) && (
            <span className="text-warn">{t("remediation.lowConfWarning")}</span>
          )}
          {can("remediation:approve") && status === "pending" && (
            <>
              <Button size="xs" variant="secondary" icon={<Check className="h-3.5 w-3.5" />} loading={bulk.isPending && bulk.variables === "approve"} onClick={() => bulk.mutate("approve")}>{t("remediation.approve")}</Button>
              <Button size="xs" variant="ghost" icon={<X className="h-3.5 w-3.5" />} onClick={() => bulk.mutate("reject")}>{t("remediation.reject")}</Button>
            </>
          )}
          {can("remediation:apply") && status === "approved" && (
            <ConfirmButton size="xs" variant="primary" icon={<Play className="h-3.5 w-3.5" />} title={t("remediation.bulkApplyTitle")} message={t("remediation.bulkApplyText", { n: selected.size })} onConfirm={() => bulk.mutateAsync("apply")}>
              {t("remediation.apply")}
            </ConfirmButton>
          )}
        </div>
      )}
      {!selected.size && <div className="mb-4" />}

      {q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : q.isPending ? <LoadingBlock rows={5} /> : items.length === 0 ? (
        <Card><EmptyState icon={<Inbox />} title={t("remediation.empty")}
          description={filtered ? t("remediation.emptyFiltered") : status === "pending" ? t("remediation.emptyPending") : undefined}
          action={filtered ? <Button size="sm" variant="secondary" icon={<X className="h-4 w-4" />} onClick={clearFilters}>{t("remediation.clearFilters")}</Button> : undefined} /></Card>
      ) : (
        <Busy busy={q.isPlaceholderData}>
        <div className="space-y-3">
          {(status === "pending" || status === "approved") && (
            <label className="flex items-center gap-2 px-1 text-xs text-fg-3">
              <input type="checkbox" checked={items.every((p) => selected.has(p.id))} onChange={(e) => setSelected(e.target.checked ? new Set(items.map((p) => p.id)) : new Set())} className="accent-[rgb(var(--accent))]" />
              {t("remediation.selectPage")}
            </label>
          )}
          {items.map((p) => (
            <Card key={p.id} className={cn("p-4 transition", selected.has(p.id) && "border-accent/50 shadow-glow")}>
              <div className="flex flex-wrap items-start gap-4">
                {(p.status === "pending" || p.status === "approved") && (
                  <input type="checkbox" aria-label="select" checked={selected.has(p.id)} onChange={() => toggle(p.id)} className="mt-1 accent-[rgb(var(--accent))]" />
                )}
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <Link to={`/app/inventory?resource=${p.resource_id}`} className="truncate font-medium hover:text-accent">{p.resource?.name || shortArn(p.arn)}</Link>
                    <Badge tone={proposalTone(p.status)} dot>{t(`proposalStatus.${p.status}` as TKey)}</Badge>
                    <SourceBadge source={p.source} />
                    <IacBadge managedBy={p.resource?.managed_by} tool={p.resource?.iac_tool} />
                    {p.agent_run_id && <Badge tone="violet">{t("remediation.byAgent")}</Badge>}
                    {p.job_id && !p.agent_run_id && <Badge tone="violet"><Sparkles className="h-3 w-3" /> {t("remediation.byJob")}</Badge>}
                  </div>
                  <div className="mt-0.5 truncate font-mono text-2xs text-fg-3">{p.resource?.resource_type} · {p.resource?.account_name} · {p.resource?.region}</div>
                  <div className="mt-3"><ChangeList changes={p.changes} /></div>
                  {p.resource?.managed_by === "iac" && (p.status === "pending" || p.status === "approved") && (
                    <p className="mt-2 flex flex-wrap items-center gap-2 text-2xs text-fg-3">
                      <Code2 className="h-3.5 w-3.5 text-accent" />
                      {t("iac.fixHint", { tool: p.resource.iac_tool || t("iac.iac") })}
                      {p.resource.iac_source && /^https?:\/\//i.test(p.resource.iac_source) && (
                        <a href={p.resource.iac_source} target="_blank" rel="noopener noreferrer" className="text-accent hover:underline">{t("iac.openRepo")}</a>
                      )}
                    </p>
                  )}
                  {p.rationale && (p.source === "ai" || p.source === "hybrid") && (
                    <p className="mt-3 rounded-lg border border-accent-2/25 bg-accent-2/5 px-3 py-2 text-xs text-fg-2">
                      <Sparkles className="mr-1 inline h-3 w-3 text-accent-2" />{p.rationale}
                      {p.meta?.model && <span className="ml-2 font-mono text-2xs text-fg-3">{p.meta.model}</span>}
                    </p>
                  )}
                  {p.error && <p className="mt-2 rounded-lg bg-bad/10 px-3 py-2 text-xs text-bad">{p.error}</p>}
                  {p.resource?.deleted_at && (
                    <p className="mt-2 flex flex-wrap items-center gap-1.5 rounded-lg border border-line bg-panel-2/40 px-3 py-2 text-xs text-fg-2">
                      <Trash2 className="h-3.5 w-3.5 text-fg-3" />
                      {t("remediation.deletedOn", { when: fmtRelative(p.resource.deleted_at, locale) })} —{" "}
                      {p.resource.gone_reason === "deleted_in_config" ? t("remediation.goneConfig")
                        : p.resource.gone_reason ? t("remediation.goneNotFound") : t("remediation.goneScan")}
                    </p>
                  )}
                  <div className="mt-3 text-2xs text-fg-3">
                    {t("remediation.createdBy", { by: p.created_by, when: fmtRelative(p.created_at, locale) })}
                    {p.decided_by && ` · ${t("remediation.decidedBy", { by: p.decided_by })}`}
                    {p.applied_by && ` · ${t("remediation.appliedBy", { by: p.applied_by, when: fmtRelative(p.applied_at, locale) })}`}
                  </div>
                </div>
                <div className="flex w-full flex-col items-stretch gap-2 sm:w-auto sm:min-w-[170px]">
                  <div className="text-right">
                    <div className="label">{t("remediation.confidence")}</div>
                    <div className={cn("font-display text-2xl font-semibold", p.confidence >= 0.9 ? "text-ok" : p.confidence >= 0.7 ? "text-warn" : "text-bad")}>{Math.round(p.confidence * 100)}%</div>
                  </div>
                  {p.status === "pending" && !p.resource?.deleted_at && (
                    <>
                      {can("remediation:apply") && can("remediation:approve") && (
                        <Button size="sm" variant="primary" icon={<CheckCheck className="h-4 w-4" />} loading={act.isPending && act.variables?.id === p.id && act.variables.action === "approveApply"} onClick={() => act.mutate({ id: p.id, action: "approveApply" })}>{t("remediation.approveApply")}</Button>
                      )}
                      {can("remediation:approve") && (
                        <div className="flex gap-2">
                          <Button size="sm" className="flex-1" icon={<Check className="h-4 w-4" />} onClick={() => act.mutate({ id: p.id, action: "approve" })}>{t("remediation.approve")}</Button>
                          <Button size="sm" variant="ghost" icon={<X className="h-4 w-4" />} onClick={() => act.mutate({ id: p.id, action: "reject" })} aria-label={t("remediation.reject")} />
                        </div>
                      )}
                      {can("remediation:propose") && <Button size="sm" variant="ghost" icon={<Pencil className="h-4 w-4" />} onClick={() => setEditing(p)}>{t("common.edit")}</Button>}
                    </>
                  )}
                  {p.status === "approved" && can("remediation:apply") && (
                    <Button size="sm" variant="primary" icon={<Play className="h-4 w-4" />} loading={act.isPending && act.variables?.id === p.id} onClick={() => act.mutate({ id: p.id, action: "apply" })}>{t("remediation.apply")}</Button>
                  )}
                  {p.status === "applied" && can("remediation:apply") && (
                    <ConfirmButton size="sm" variant="outline" icon={<Undo2 className="h-4 w-4" />} title={t("remediation.rollback")} message={t("remediation.rollbackText")} onConfirm={() => act.mutateAsync({ id: p.id, action: "rollback" })}>
                      {t("remediation.rollback")}
                    </ConfirmButton>
                  )}
                </div>
              </div>
            </Card>
          ))}
          <Card><Pagination offset={offset} limit={LIMIT} total={q.data?.total ?? 0} onChange={setOffset} /></Card>
        </div>
        </Busy>
      )}
      {editing && <EditModal proposal={editing} onClose={() => setEditing(null)} onDone={refresh} />}
      {applyAllOpen && (status === "pending" || status === "approved") && (
        <ApplyAllModal body={{ status, ...filters }} chips={chips} onClose={() => setApplyAllOpen(false)}
          onStarted={(id) => { setApplyAllOpen(false); setApplyJob(id); refresh(); }} />
      )}
      {applyJob && (
        <ApplyTracker jobId={applyJob} onClose={() => { setApplyJob(null); refresh(); }}
          onShowStatus={(s) => { setApplyJob(null); changeTab(s); refresh(); }} />
      )}
    </div>
  );
}

function EditModal({ proposal, onClose, onDone }: { proposal: Proposal; onClose: () => void; onDone: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const [rows, setRows] = useState(proposal.changes.map((c) => ({ op: c.op, key: c.key, to: c.to ?? "" })));
  const save = useMutation({
    mutationFn: () => api.remediation.edit(proposal.id, rows.filter((r) => r.key.trim()).map((r) => ({ op: r.op, key: r.key.trim(), to: r.op === "set" ? r.to.trim() : null }))),
    onSuccess: () => { toast.push(t("common.saved"), "ok"); onClose(); onDone(); },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  return (
    <Modal
      open
      onClose={onClose}
      size="lg"
      title={t("remediation.editTitle")}
      subtitle={t("remediation.editHint")}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" loading={save.isPending} onClick={() => save.mutate()}>{t("common.save")}</Button>
        </>
      }
    >
      <div className="space-y-2">
        {rows.map((r, i) => (
          <div key={i} className="grid grid-cols-[110px,1fr,1.4fr,auto] items-center gap-2">
            <Select value={r.op} onChange={(e) => setRows((rs) => rs.map((x, j) => (j === i ? { ...x, op: e.target.value as "set" | "remove" } : x)))}>
              <option value="set">set</option>
              <option value="remove">remove</option>
            </Select>
            <Input className="font-mono text-xs" value={r.key} onChange={(e) => setRows((rs) => rs.map((x, j) => (j === i ? { ...x, key: e.target.value } : x)))} />
            <Input className="font-mono text-xs" value={r.to} disabled={r.op === "remove"} onChange={(e) => setRows((rs) => rs.map((x, j) => (j === i ? { ...x, to: e.target.value } : x)))} />
            <Button size="xs" variant="ghost" icon={<Trash2 className="h-3.5 w-3.5" />} aria-label="delete" onClick={() => setRows((rs) => rs.filter((_, j) => j !== i))} />
          </div>
        ))}
        <Field>
          <Button size="sm" variant="ghost" icon={<Plus className="h-4 w-4" />} onClick={() => setRows((rs) => [...rs, { op: "set", key: "", to: "" }])}>{t("inventory.addTag")}</Button>
        </Field>
      </div>
    </Modal>
  );
}
