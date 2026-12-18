import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, BookOpenCheck, CalendarClock, CheckCircle2, ChevronRight, Circle, Pencil, Play, Plus, ShieldAlert, Sparkles, Tags, Trash2, XCircle } from "lucide-react";
import { useState } from "react";
import { TokenChip } from "../components/ai/kit";
import { Badge, PulseDot } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card, CardHeader } from "../components/ui/Card";
import { ChipsInput, Field, Input, Segmented, Textarea, Toggle } from "../components/ui/Field";
import { ConfirmButton, PageHeader } from "../components/ui/Layout";
import { Modal } from "../components/ui/Modal";
import { EmptyState, ErrorState, LoadingBlock, ProgressBar } from "../components/ui/States";
import { Tabs } from "../components/ui/Tabs";
import { useI18n, type TKey } from "../i18n";
import { api, type Agent, type AgentEngine, type AgentInput, type AgentRun } from "../lib/api";
import { useAuth } from "../lib/auth-context";
import { cn } from "../lib/cn";
import { fmtDate, fmtRelative } from "../lib/format";
import { errMsg, useToast } from "../lib/toast-context";
import { runTone } from "../lib/tones";
import { LaunchModal } from "./agents/LaunchModal";
import { MODE_META, RUN_STEPS } from "./agents/meta";
import { RunTracker } from "./agents/RunTracker";
import { SkillsPanel } from "./agents/SkillsPanel";
import { CRON_PRESETS } from "../lib/cron";

const STEPS = RUN_STEPS;

function Pipeline({ run }: { run: AgentRun }) {
  const { t } = useI18n();
  const byStep = new Map<string, { status: string; message: string }>();
  run.steps.forEach((s) => byStep.set(s.step, s));
  return (
    <ol className="flex flex-wrap items-center gap-1">
      {STEPS.map((s, i) => {
        const st = byStep.get(s)?.status;
        const Icon = st === "done" ? CheckCircle2 : st === "failed" ? XCircle : Circle;
        return (
          <li key={s} className="flex items-center gap-1" title={byStep.get(s)?.message}>
            <span className={cn("flex items-center gap-1 rounded-full px-2 py-0.5 text-2xs", st === "done" ? "bg-ok/10 text-ok" : st === "running" ? "bg-accent/10 text-accent" : st === "failed" ? "bg-bad/10 text-bad" : st ? "bg-warn/10 text-warn" : "bg-panel-2 text-fg-3")}>
              {st === "running" ? <PulseDot tone="accent" /> : <Icon className="h-3 w-3" />}
              {t(`agents.step.${s}` as TKey)}
            </span>
            {i < STEPS.length - 1 && <span className="h-px w-3 bg-line" />}
          </li>
        );
      })}
    </ol>
  );
}

function RunStages({ run }: { run: AgentRun }) {
  const { t } = useI18n();
  const step = run.steps.find((s) => s.step === "propose" && s.stages);
  if (!step?.stages) return null;
  return (
    <div className="mt-2 flex flex-wrap items-center gap-2 text-2xs">
      {(["rule", "neighbour", "ai"] as const).map((k) => (
        <Badge key={k} tone={k === "ai" ? "violet" : k === "neighbour" ? "accent" : "neutral"}>{t(`ai.source.${k}` as TKey)} · {step.stages?.[k] ?? 0}</Badge>
      ))}
      <TokenChip usage={{ input: step.tokens ?? 0, output: 0 }} saved={step.saved} />
    </div>
  );
}

export default function AgentsPage() {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [editing, setEditing] = useState<{ agent?: Agent; tab: "config" | "skills" } | null>(null);
  const [focus, setFocus] = useState<string | null>(null);
  const [launching, setLaunching] = useState<Agent | null>(null);
  const [tracking, setTracking] = useState<{ runId: string; name: string } | null>(null);
  const agents = useQuery({
    queryKey: ["agents"],
    queryFn: api.agents.list,
    refetchInterval: (q) => (q.state.data?.some((a) => a.running) ? 3000 : 30_000),
  });
  const platform = useQuery({ queryKey: ["platform-settings"], queryFn: api.settings.platform, enabled: can("settings:read") });
  const current = focus ?? agents.data?.[0]?.id ?? null;
  const anyRunning = agents.data?.some((a) => a.running) ?? false;
  const runs = useQuery({
    queryKey: ["agent-runs", current],
    queryFn: () => api.agents.runs(current ?? undefined, 20),
    enabled: !!current,
    refetchInterval: anyRunning ? 3000 : false,
  });
  const run = useMutation({
    mutationFn: (id: string) => api.agents.run(id),
    onSuccess: (r) => {
      toast.push(t("agents.started"), "info");
      setTracking({ runId: r.id, name: agents.data?.find((a) => a.id === r.agent_id)?.name ?? "" });
      qc.invalidateQueries({ queryKey: ["agents"] });
      qc.invalidateQueries({ queryKey: ["agent-runs"] });
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });

  return (
    <div>
      <PageHeader
        icon={<Bot />}
        title={t("agents.title")}
        subtitle={t("agents.subtitle")}
        actions={can("agents:write") && <Button size="sm" variant="primary" icon={<Plus className="h-4 w-4" />} onClick={() => setEditing({ tab: "config" })}>{t("agents.new")}</Button>}
      />

      {platform.data?.autopilot_paused && (
        <p className="mb-4 flex items-start gap-2 rounded-lg border border-warn/30 bg-warn/10 p-3 text-xs text-warn">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />{t("agents.pausedBanner")}
        </p>
      )}
      {agents.isError ? <ErrorState error={agents.error} /> : agents.isPending ? <LoadingBlock rows={3} /> : agents.data.length === 0 ? (
        <Card><EmptyState icon={<Bot />} title={t("agents.empty")} description={t("agents.emptyText")} /></Card>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {agents.data.map((a) => {
            const M = MODE_META[a.mode];
            return (
              <Card key={a.id} className={cn("relative cursor-pointer overflow-hidden p-5 transition hover:border-accent/40", current === a.id && "ring-gradient", !a.enabled && "opacity-60")} onClick={() => setFocus(a.id)}>
                {a.running && <div className="absolute inset-x-0 top-0 h-0.5 overflow-hidden"><div className="h-full w-1/3 animate-scan bg-gradient-to-r from-transparent via-[rgb(var(--accent))] to-transparent" /></div>}
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-3">
                    <div className={cn("rounded-xl p-2.5", { info: "bg-info/10 text-info", accent: "bg-accent/10 text-accent", violet: "bg-accent-2/10 text-accent-2" }[M.tone])}><M.icon className="h-5 w-5" /></div>
                    <div>
                      <div className="font-display text-base font-semibold">{a.name}</div>
                      <Badge tone={M.tone}>{t(`agents.mode.${a.mode}` as TKey)}</Badge>
                    </div>
                  </div>
                  {a.running ? <Badge tone="accent"><PulseDot tone="accent" /> {t("agents.running")}</Badge> : !a.enabled && <Badge>{t("common.disabled")}</Badge>}
                </div>
                {a.description && <p className="mt-3 line-clamp-2 text-xs text-fg-3">{a.description}</p>}
                <dl className="mt-4 grid grid-cols-2 gap-2 text-xs">
                  <div className="rounded-lg bg-panel-2/50 p-2"><dt className="text-fg-3">{t("agents.schedule")}</dt><dd className="mt-0.5 font-mono">{a.schedule_cron ?? t("agents.manual")}</dd></div>
                  <div className="rounded-lg bg-panel-2/50 p-2"><dt className="text-fg-3">{t("agents.scope")}</dt><dd className="mt-0.5">{a.account_ids.length ? t("agents.nAccounts", { n: a.account_ids.length }) : t("agents.allAccounts")}</dd></div>
                  <div className="rounded-lg bg-panel-2/50 p-2"><dt className="text-fg-3">{t("agents.threshold")}</dt><dd className="mt-0.5">{Math.round(a.min_confidence * 100)}% · {a.max_changes_per_run}/run</dd></div>
                  <div className="rounded-lg bg-panel-2/50 p-2"><dt className="text-fg-3">{t("agents.lastRun")}</dt><dd className="mt-0.5">{fmtRelative(a.last_run_at, locale)}</dd></div>
                </dl>
                <div className="mt-3 flex flex-wrap gap-1.5">
                  {a.engine === "full" && <Badge tone="violet"><Sparkles className="h-3 w-3" /> {t("ai.agent.engines.full")}</Badge>}
                  {a.engine === "neighbour" && <Badge tone="accent">{t("ai.agent.engines.neighbour")}</Badge>}
                  {a.dry_run && <Badge tone="warn">dry-run</Badge>}
                  {!a.allow_overwrite && <Badge tone="ok">{t("agents.noOverwrite")}</Badge>}
                  {a.protected_keys.length > 0 && <Badge><ShieldAlert className="h-3 w-3" /> {a.protected_keys.length}</Badge>}
                  {a.target_keys.length > 0 && <Badge tone="accent"><Tags className="h-3 w-3" /> {a.target_keys.join(", ")}</Badge>}
                  {!!a.skills && (
                    <button type="button" onClick={(e) => { e.stopPropagation(); if (can("agents:write")) setEditing({ agent: a, tab: "skills" }); }}>
                      <Badge tone="info"><BookOpenCheck className="h-3 w-3" /> {t("agents.skills.badge", { n: a.skills })}</Badge>
                    </button>
                  )}
                </div>
                {a.running && a.last_run && (
                  <button type="button" onClick={(e) => { e.stopPropagation(); setTracking({ runId: a.last_run!.id, name: a.name }); }}
                    className="mt-3 flex w-full items-center gap-2 rounded-lg border border-accent/30 bg-accent/5 px-3 py-2 text-left text-xs text-accent hover:bg-accent/10">
                    <PulseDot tone="accent" /> <span className="flex-1">{t("agents.tracker.follow")}</span> <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                )}
                <div className="mt-4 flex gap-2" onClick={(e) => e.stopPropagation()}>
                  {can("agents:run") && (
                    <>
                      <Button size="sm" variant="primary" icon={<Play className="h-4 w-4" />} disabled={a.running} onClick={() => setLaunching(a)}>{t("agents.launch.button")}</Button>
                      {a.mode === "autopilot" ? (
                        <ConfirmButton size="sm" variant="ghost" disabled={a.running} title={t("agents.runNow")} message={t("room.confirmAutopilot")}
                          onConfirm={() => run.mutateAsync(a.id)}>{t("agents.runNow")}</ConfirmButton>
                      ) : (
                        <Button size="sm" variant="ghost" disabled={a.running} loading={run.isPending && run.variables === a.id} onClick={() => run.mutate(a.id)} title={t("agents.runNowHint")}>{t("agents.runNow")}</Button>
                      )}
                    </>
                  )}
                  {can("agents:write") && <Button size="sm" variant="ghost" icon={<Pencil className="h-4 w-4" />} onClick={() => setEditing({ agent: a, tab: "config" })}>{t("common.edit")}</Button>}
                </div>
              </Card>
            );
          })}
        </div>
      )}

      {current && (
        <Card className="mt-6">
          <CardHeader icon={<CalendarClock className="h-4 w-4" />} title={t("agents.history", { name: agents.data?.find((a) => a.id === current)?.name ?? "" })} />
          <div className="p-4">
            {runs.isPending ? <LoadingBlock rows={3} /> : (runs.data?.length ?? 0) === 0 ? <EmptyState className="py-8" title={t("agents.noRuns")} /> : (
              <ul className="space-y-3">
                {runs.data?.map((r) => (
                  <li key={r.id} className="cursor-pointer rounded-xl border border-line bg-panel-2/30 p-4 transition hover:border-accent/40"
                    onClick={() => setTracking({ runId: r.id, name: agents.data?.find((a) => a.id === r.agent_id)?.name ?? "" })}>
                    <div className="flex flex-wrap items-center gap-3">
                      <Badge tone={runTone(r.status)} dot>{t(`runStatus.${r.status}` as TKey)}</Badge>
                      <span className="text-xs text-fg-3">{fmtDate(r.started_at, locale)} · {r.trigger} · {r.triggered_by}</span>
                      {r.params?.target_keys && r.params.target_keys.length > 0 && <Badge tone="accent"><Tags className="h-3 w-3" /> {r.params.target_keys.join(", ")}</Badge>}
                      <div className="ml-auto flex gap-4 text-xs">
                        <span>{t("agents.findings", { n: r.findings })}</span>
                        <span className="text-accent">{t("agents.proposals", { n: r.proposals_created })}</span>
                        <span className="text-ok">{t("agents.applied", { n: r.auto_applied })}</span>
                        {r.failed > 0 && <span className="text-bad">{t("agents.failed", { n: r.failed })}</span>}
                      </div>
                    </div>
                    <div className="mt-3"><Pipeline run={r} /></div>
                    {r.status === "running" && r.progress?.apply?.total ? (
                      <ProgressBar className="mt-3" value={r.progress.apply.done ?? 0} max={r.progress.apply.total} />
                    ) : null}
                    <RunStages run={r} />
                    {r.summary && <p className="mt-2 text-xs text-fg-2">{r.summary}</p>}
                    {r.status === "failed" && r.steps.at(-1) && <p className="mt-2 text-xs text-bad">{r.steps.at(-1)?.message}</p>}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </Card>
      )}

      {editing && <AgentModal agent={editing.agent} initialTab={editing.tab} onClose={() => setEditing(null)} />}
      {launching && (
        <LaunchModal agent={launching} onClose={() => setLaunching(null)} onStarted={(r) => {
          setTracking({ runId: r.id, name: launching.name });
          setLaunching(null);
          qc.invalidateQueries({ queryKey: ["agents"] });
          qc.invalidateQueries({ queryKey: ["agent-runs"] });
        }} />
      )}
      {tracking && <RunTracker runId={tracking.runId} agentName={tracking.name} onClose={() => setTracking(null)} />}
    </div>
  );
}

function AgentModal({ agent, onClose, initialTab = "config" }: { agent?: Agent; onClose: () => void; initialTab?: "config" | "skills" }) {
  const { t } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const accounts = useQuery({ queryKey: ["accounts"], queryFn: api.accounts.list, enabled: can("accounts:read") });
  const tax = useQuery({ queryKey: ["taxonomy"], queryFn: api.taxonomy.get, enabled: can("taxonomy:read") });
  const [f, setF] = useState<AgentInput>({
    name: agent?.name ?? "", description: agent?.description ?? "", enabled: agent?.enabled ?? true, mode: agent?.mode ?? "propose",
    schedule_cron: agent?.schedule_cron ?? "0 6 * * *", account_ids: agent?.account_ids ?? [], resource_types: agent?.resource_types ?? [],
    use_ai: agent?.use_ai ?? true, engine: agent?.engine ?? "full", token_budget: agent?.token_budget ?? 100_000,
    min_confidence: agent?.min_confidence ?? 0.9, max_changes_per_run: agent?.max_changes_per_run ?? 50,
    protected_keys: agent?.protected_keys ?? [], target_keys: agent?.target_keys ?? [], allow_overwrite: agent?.allow_overwrite ?? false, dry_run: agent?.dry_run ?? false,
    notify: agent?.notify ?? true,
  });
  const set = <K extends keyof AgentInput>(k: K, v: AgentInput[K]) => setF((x) => ({ ...x, [k]: v }));
  const [tab, setTab] = useState<"config" | "skills">(initialTab);
  const save = useMutation({
    mutationFn: () => {
      const body = { ...f, schedule_cron: f.schedule_cron?.trim() || null };
      return agent ? api.agents.update(agent.id, body) : api.agents.create(body);
    },
    onSuccess: () => { toast.push(t("common.saved"), "ok"); qc.invalidateQueries({ queryKey: ["agents"] }); onClose(); },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });

  return (
    <Modal
      open
      onClose={onClose}
      size="xl"
      title={agent ? agent.name : t("agents.new")}
      subtitle={t("agents.modalHint")}
      footer={tab === "skills" ? <Button variant="ghost" onClick={onClose}>{t("common.close")}</Button> : (
        <>
          {agent && (
            <ConfirmButton className="mr-auto" variant="danger" icon={<Trash2 className="h-4 w-4" />} title={t("agents.delete")} message={t("agents.deleteText", { name: agent.name })}
              onConfirm={async () => { await api.agents.remove(agent.id); qc.invalidateQueries({ queryKey: ["agents"] }); onClose(); }}>
              {t("common.delete")}
            </ConfirmButton>
          )}
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" loading={save.isPending} disabled={!f.name.trim()} onClick={() => save.mutate()}>{t("common.save")}</Button>
        </>
      )}
    >
      <Tabs value={tab} onChange={setTab} className="-mt-2 mb-5" tabs={[
        { value: "config", label: t("agents.skills.tabConfig"), icon: <Bot className="h-4 w-4" /> },
        { value: "skills", label: t("agents.skills.tab"), icon: <BookOpenCheck className="h-4 w-4" />, count: agent?.skills },
      ]} />
      {tab === "config" ? (
      <div className="grid gap-6 lg:grid-cols-2">
        <div className="space-y-4">
          <Field label={t("agents.name")}><Input value={f.name} onChange={(e) => set("name", e.target.value)} /></Field>
          <Field label={t("taxonomy.description")}><Textarea value={f.description} onChange={(e) => set("description", e.target.value)} /></Field>
          <div>
            <div className="mb-2 text-xs font-medium text-fg-2">{t("agents.autonomy")}</div>
            <div className="grid gap-2">
              {(["observe", "propose", "autopilot"] as const).map((m) => {
                const M = MODE_META[m];
                return (
                  <button key={m} type="button" onClick={() => set("mode", m)} className={cn("flex items-start gap-3 rounded-xl border p-3 text-left transition", f.mode === m ? "border-accent/60 bg-accent/5" : "border-line hover:border-accent/30")}>
                    <M.icon className={cn("mt-0.5 h-4 w-4", f.mode === m ? "text-accent" : "text-fg-3")} />
                    <div>
                      <div className="text-sm font-medium">{t(`agents.mode.${m}` as TKey)}</div>
                      <div className="text-xs text-fg-3">{t(`agents.modeHint.${m}` as TKey)}</div>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
          <Field label={t("agents.schedule")} hint={t("agents.cronHint")}>
            <div className="mb-2 flex flex-wrap gap-1.5">
              {CRON_PRESETS.map((p) => (
                <button key={p.key} type="button" onClick={() => set("schedule_cron", p.cron)} className={cn("rounded-md border px-2 py-1 text-2xs", (f.schedule_cron ?? "") === p.cron ? "border-accent/60 text-accent" : "border-line text-fg-3 hover:text-fg")}>
                  {t(p.key)}
                </button>
              ))}
            </div>
            <Input className="font-mono" value={f.schedule_cron ?? ""} onChange={(e) => set("schedule_cron", e.target.value)} placeholder="0 6 * * *" />
          </Field>
        </div>
        <div className="space-y-4">
          <Field label={t("agents.accounts")} hint={t("agents.accountsHint")}>
            <div className="max-h-36 space-y-1 overflow-y-auto rounded-lg border border-line p-2">
              {accounts.data?.accounts.map((a) => (
                <label key={a.id} className="flex items-center gap-2 rounded px-1.5 py-1 text-sm hover:bg-panel-2">
                  <input type="checkbox" checked={f.account_ids.includes(a.id)} onChange={(e) => set("account_ids", e.target.checked ? [...f.account_ids, a.id] : f.account_ids.filter((x) => x !== a.id))} className="accent-[rgb(var(--accent))]" />
                  {a.name} <span className="text-2xs text-fg-3">{a.aws_account_id}</span>
                </label>
              )) ?? <span className="text-xs text-fg-3">—</span>}
            </div>
          </Field>
          <Field label={t("agents.resourceTypes")} hint={t("taxonomy.appliesToHint")}><ChipsInput mono value={f.resource_types} onChange={(v) => set("resource_types", v)} placeholder="ec2:*, s3:bucket" /></Field>
          <Field label={t("ai.agent.engine")} hint={t(`ai.agent.engineHint.${f.engine}` as TKey)}>
            <Segmented value={f.engine} onChange={(v) => set("engine", v)}
              options={(["rules", "neighbour", "full"] as AgentEngine[]).map((e) => ({ value: e, label: t(`ai.agent.engines.${e}` as TKey) }))} />
          </Field>
          {f.engine === "full" && (
            <Field label={t("ai.agent.tokenBudget")} hint={t("ai.agent.tokenBudgetHint")}>
              <Input type="number" min={1000} step={1000} value={f.token_budget} onChange={(e) => set("token_budget", Math.max(1000, Number(e.target.value) || 1000))} />
            </Field>
          )}
          <Field label={t("agents.minConfidence", { n: Math.round(f.min_confidence * 100) })} hint={t("agents.minConfidenceHint")}>
            <input type="range" min={0.5} max={1} step={0.01} value={f.min_confidence} onChange={(e) => set("min_confidence", Number(e.target.value))} className="w-full accent-[rgb(var(--accent))]" />
          </Field>
          <Field label={t("agents.budget")} hint={t("agents.budgetHint")}><Input type="number" min={1} max={1000} value={f.max_changes_per_run} onChange={(e) => set("max_changes_per_run", Math.max(1, Math.min(1000, Number(e.target.value) || 1)))} /></Field>
          <Field label={t("agents.targetKeys")} hint={t("agents.targetKeysHint")}>
            <div className="flex flex-wrap gap-1.5">
              {(tax.data?.dimensions ?? []).filter((d) => d.is_active).map((d) => {
                const on = f.target_keys.includes(d.key);
                return (
                  <button key={d.id} type="button" onClick={() => set("target_keys", on ? f.target_keys.filter((k) => k !== d.key) : [...f.target_keys, d.key])}
                    className={cn("rounded-lg border px-2.5 py-1 font-mono text-xs transition", on ? "border-accent/60 bg-accent/10" : "border-line text-fg-3 hover:border-accent/30")}>
                    {d.key}
                  </button>
                );
              })}
            </div>
          </Field>
          <Field label={t("agents.protectedKeys")} hint={t("agents.protectedKeysHint")}><ChipsInput mono value={f.protected_keys} onChange={(v) => set("protected_keys", v)} placeholder="CostCenter" /></Field>
          <div className="space-y-3 rounded-xl border border-line p-3">
            {f.mode === "autopilot" && <p className="text-2xs text-accent-2">{t("ai.agent.autopilotGuard")}</p>}
            <Toggle checked={f.allow_overwrite} onChange={(v) => set("allow_overwrite", v)} label={t("agents.allowOverwrite")} hint={t("agents.allowOverwriteHint")} />
            <Toggle checked={f.dry_run} onChange={(v) => set("dry_run", v)} label={t("agents.dryRun")} hint={t("agents.dryRunHint")} />
            <Toggle checked={f.notify} onChange={(v) => set("notify", v)} label={t("agents.notify")} />
            <Toggle checked={f.enabled} onChange={(v) => set("enabled", v)} label={t("common.enabled")} />
          </div>
        </div>
      </div>
      ) : agent ? <SkillsPanel agent={agent} /> : <p className="py-10 text-center text-sm text-fg-3">{t("agents.skills.saveFirst")}</p>}
    </Modal>
  );
}
