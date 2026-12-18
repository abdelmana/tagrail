import { useMutation, useQuery } from "@tanstack/react-query";
import { Layers3, Play, Tags } from "lucide-react";
import { useDeferredValue, useState } from "react";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Field, Input, Segmented, Toggle } from "../../components/ui/Field";
import { Modal } from "../../components/ui/Modal";
import { Skeleton } from "../../components/ui/States";
import { useI18n, type TKey } from "../../i18n";
import { api, type Agent, type AgentMode, type AgentRun, type RunOverrides } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { fmtNumber } from "../../lib/format";
import { errMsg, useToast } from "../../lib/toast-context";
import { MODE_META } from "./meta";

/** One-off mass processing: which tags, what to do, from which confidence — without editing the agent. */
export function LaunchModal({ agent, onClose, onStarted }: { agent: Agent; onClose: () => void; onStarted: (r: AgentRun) => void }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const tax = useQuery({ queryKey: ["taxonomy"], queryFn: api.taxonomy.get, enabled: can("taxonomy:read") });
  const [scope, setScope] = useState<"all" | "some">(agent.target_keys.length ? "some" : "all");
  const [keys, setKeys] = useState<string[]>(agent.target_keys);
  const [mode, setMode] = useState<AgentMode>(agent.mode);
  const [conf, setConf] = useState(agent.min_confidence);
  const [max, setMax] = useState(agent.max_changes_per_run);
  const [skipScan, setSkipScan] = useState(true);
  const [dryRun, setDryRun] = useState(agent.dry_run);

  const overrides: RunOverrides = {
    mode, target_keys: scope === "all" ? [] : keys, min_confidence: conf, max_changes_per_run: max, dry_run: dryRun, skip_scan: skipScan,
  };
  const deferred = useDeferredValue(JSON.stringify({ ...overrides, mode: "observe" }));
  const preview = useQuery({
    queryKey: ["agent-preview", agent.id, deferred],
    queryFn: () => api.agents.preview(agent.id, JSON.parse(deferred) as RunOverrides),
    placeholderData: (p) => p,
  });
  const start = useMutation({
    mutationFn: () => api.agents.run(agent.id, overrides),
    onSuccess: (r) => { toast.push(t("agents.started"), "info"); onStarted(r); },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });

  const dims = (tax.data?.dimensions ?? []).filter((d) => d.is_active);
  const counts = new Map((preview.data?.all_keys ?? preview.data?.by_key ?? []).map((k) => [k.key, k.count]));
  const autopilotDenied = mode === "autopilot" && !dryRun && !can("remediation:apply");
  const p = preview.data;

  return (
    <Modal
      open
      onClose={onClose}
      size="xl"
      title={t("agents.launch.title", { name: agent.name })}
      subtitle={t("agents.launch.subtitle")}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" icon={<Play className="h-4 w-4" />} loading={start.isPending}
            disabled={(scope === "some" && keys.length === 0) || autopilotDenied || p?.resources === 0}
            onClick={() => start.mutate()}>
            {t("agents.launch.start", { n: fmtNumber(p?.will_process ?? 0, locale) })}
          </Button>
        </>
      }
    >
      <div className="grid gap-6 lg:grid-cols-[1.2fr,1fr]">
        <div className="space-y-5">
          <section>
            <div className="mb-2 flex items-center gap-2 text-sm font-medium"><Tags className="h-4 w-4 text-accent" /> {t("agents.launch.whichTags")}</div>
            <Segmented value={scope} onChange={setScope}
              options={[{ value: "all", label: t("agents.launch.allTags") }, { value: "some", label: t("agents.launch.someTags") }]} />
            <div className="mt-3 flex flex-wrap gap-1.5">
              {dims.map((d) => {
                const on = scope === "all" || keys.includes(d.key);
                return (
                  <button key={d.id} type="button" disabled={scope === "all"}
                    onClick={() => setKeys((k) => (k.includes(d.key) ? k.filter((x) => x !== d.key) : [...k, d.key]))}
                    className={cn("flex items-center gap-1.5 rounded-lg border px-2.5 py-1 font-mono text-xs transition",
                      on ? "border-accent/60 bg-accent/10 text-fg" : "border-line text-fg-3 hover:border-accent/30",
                      scope === "all" && "cursor-default")}>
                    {d.key}
                    <span className="rounded bg-panel-2 px-1 text-2xs text-fg-2">{fmtNumber(counts.get(d.key) ?? 0, locale)}</span>
                  </button>
                );
              })}
            </div>
            <p className="mt-2 text-2xs text-fg-3">{t("agents.launch.tagsHint")}</p>
          </section>

          <section>
            <div className="mb-2 text-sm font-medium">{t("agents.launch.whatToDo")}</div>
            <div className="grid gap-2 sm:grid-cols-3">
              {(["observe", "propose", "autopilot"] as const).map((m) => {
                const M = MODE_META[m];
                return (
                  <button key={m} type="button" onClick={() => setMode(m)}
                    className={cn("rounded-xl border p-3 text-left transition", mode === m ? "border-accent/60 bg-accent/5" : "border-line hover:border-accent/30")}>
                    <M.icon className={cn("h-4 w-4", mode === m ? "text-accent" : "text-fg-3")} />
                    <div className="mt-1.5 text-sm font-medium">{t(`agents.mode.${m}` as TKey)}</div>
                    <div className="text-2xs text-fg-3">{t(`agents.launch.modeHint.${m}` as TKey)}</div>
                  </button>
                );
              })}
            </div>
          </section>

          {mode === "autopilot" && (
            <section className="rounded-xl border border-accent-2/30 bg-accent-2/5 p-4">
              <Field label={t("agents.launch.confidence", { n: Math.round(conf * 100) })} hint={t("agents.launch.confidenceHint", { n: Math.round(conf * 100) })}>
                <input type="range" min={0.5} max={1} step={0.01} value={conf} onChange={(e) => setConf(Number(e.target.value))} className="w-full accent-[rgb(var(--accent-2))]" />
              </Field>
              <div className="mt-3"><Toggle checked={dryRun} onChange={setDryRun} label={t("agents.dryRun")} hint={t("agents.dryRunHint")} /></div>
              {autopilotDenied && <p className="mt-2 text-xs text-bad">{t("agents.launch.autopilotDenied")}</p>}
            </section>
          )}
        </div>

        <div className="space-y-5">
          <section className="rounded-2xl border border-line bg-panel-2/40 p-4">
            <div className="label mb-3 flex items-center gap-2"><Layers3 className="h-4 w-4" /> {t("agents.launch.scope")}</div>
            {scope === "some" && keys.length === 0 ? <p className="text-sm text-fg-3">{t("agents.launch.pickTags")}</p> : !p ? <Skeleton className="h-20" /> : (
              <>
                <div className="flex items-end gap-2">
                  <span className="font-display text-3xl font-semibold">{fmtNumber(p.resources, locale)}</span>
                  <span className="pb-1 text-xs text-fg-3">{t("agents.launch.nonCompliant")}</span>
                </div>
                <p className="mt-1 text-xs text-fg-2">{t("agents.launch.willProcess", { n: fmtNumber(p.will_process, locale) })}</p>
                {p.by_key.length > 0 && (
                  <ul className="mt-3 space-y-1.5">
                    {p.by_key.slice(0, 8).map((k) => (
                      <li key={k.key} className="flex items-center gap-2 text-xs">
                        <span className="w-28 truncate font-mono">{k.key}</span>
                        <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-line">
                          <span className="block h-full rounded-full bg-gradient-to-r from-[rgb(var(--accent))] to-[rgb(var(--accent-2))]" style={{ width: `${(100 * k.count) / Math.max(1, p.resources)}%` }} />
                        </span>
                        <span className="w-12 text-right font-mono text-fg-2">{fmtNumber(k.count, locale)}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </>
            )}
          </section>
          <Field label={t("agents.launch.max")} hint={t("agents.launch.maxHint")}>
            <Input type="number" min={1} max={5000} value={max} onChange={(e) => setMax(Math.max(1, Math.min(5000, Number(e.target.value) || 1)))} />
          </Field>
          <Toggle checked={!skipScan} onChange={(v) => setSkipScan(!v)} label={t("agents.launch.rescan")} hint={t("agents.launch.rescanHint")} />
          <div className="flex flex-wrap gap-1.5">
            <Badge>{t(`ai.agent.engines.${agent.engine}` as TKey)}</Badge>
            {agent.protected_keys.length > 0 && <Badge>{t("agents.launch.protected", { keys: agent.protected_keys.join(", ") })}</Badge>}
          </div>
        </div>
      </div>
    </Modal>
  );
}
