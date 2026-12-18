import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BarChart3, CheckCircle2, EyeOff, FlaskConical, Lock, Save, ShieldCheck, Sparkles, Wrench } from "lucide-react";
import { useState } from "react";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Card, CardHeader } from "../../components/ui/Card";
import { AreaChart } from "../../components/ui/Charts";
import { Field, Input, Select, Toggle } from "../../components/ui/Field";
import { EmptyState, ErrorState, LoadingBlock } from "../../components/ui/States";
import { useI18n, type TKey } from "../../i18n";
import { api, type AIConfig } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { fmtCompact, fmtDate } from "../../lib/format";
import { errMsg, useToast } from "../../lib/toast-context";

export function AiTab() {
  const q = useQuery({ queryKey: ["ai-config"], queryFn: api.settings.ai });
  if (q.isError) return <ErrorState error={q.error} />;
  if (q.isPending) return <LoadingBlock rows={4} />;
  return (
    <div className="space-y-4">
      <AiForm initial={q.data} />
      <div className="grid gap-4 lg:grid-cols-[1.3fr,1fr]">
        <UsageCard />
        <GuardrailsCard />
      </div>
    </div>
  );
}

function AiForm({ initial }: { initial: AIConfig }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [f, setF] = useState(initial);
  const set = <K extends keyof AIConfig>(k: K, v: AIConfig[K]) => setF((x) => ({ ...x, [k]: v }));
  const accounts = useQuery({ queryKey: ["accounts"], queryFn: api.accounts.list, enabled: can("accounts:read") });
  const models = useQuery({ queryKey: ["ai-models", initial.region, initial.account_id], queryFn: api.settings.aiModels, staleTime: 10 * 60_000 });
  const status = useQuery({ queryKey: ["ai-status"], queryFn: api.ai.status });
  const ro = !can("settings:write");
  const save = useMutation({
    mutationFn: () => api.settings.saveAi(f),
    onSuccess: () => {
      toast.push(t("ai.settings.saved"), "ok");
      for (const k of ["ai-config", "ai-status", "remediation-stats", "ai-models"]) qc.invalidateQueries({ queryKey: [k] });
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const test = useMutation({ mutationFn: api.settings.testAi });
  const used = status.data?.used_today ?? 0;
  const dayPct = f.daily_token_budget ? Math.min(100, Math.round((100 * used) / f.daily_token_budget)) : 0;

  return (
    <div className="grid gap-4 lg:grid-cols-[1.3fr,1fr]">
      <Card>
        <CardHeader icon={<Sparkles className="h-4 w-4 text-accent-2" />} title={t("ai.settings.connection")} subtitle={t("ai.settings.connectionHint")} />
        <fieldset disabled={ro} className="space-y-4 p-5">
          <Toggle disabled={ro} checked={f.enabled} onChange={(v) => set("enabled", v)} label={t("settings.aiEnabled")} hint={t("settings.aiEnabledHint")} />
          <Field label={t("settings.aiAccount")} hint={t("settings.aiAccountHint")}>
            <Select value={f.account_id ?? ""} onChange={(e) => set("account_id", e.target.value || null)}>
              <option value="">{t("settings.aiDefaultCreds")}</option>
              {accounts.data?.accounts.map((a) => <option key={a.id} value={a.id}>{a.name}{a.aws_account_id ? ` · ****${a.aws_account_id.slice(-4)}` : ""}</option>)}
            </Select>
          </Field>
          <div className="grid grid-cols-2 gap-4">
            <Field label={t("settings.aiRegion")}><Input className="font-mono" value={f.region} onChange={(e) => set("region", e.target.value)} /></Field>
            <Field label={t("settings.aiMaxTokens")}><Input type="number" min={256} max={8192} value={f.max_tokens} onChange={(e) => set("max_tokens", Number(e.target.value))} /></Field>
          </div>
          <Field label={t("settings.aiModel")} hint={models.data?.error ? t("ai.settings.modelsError") : t("ai.settings.modelHint")}>
            <Input className="font-mono" list="bedrock-models" value={f.model_id} onChange={(e) => set("model_id", e.target.value)} placeholder="eu.anthropic.claude-sonnet-4-5-20250929-v1:0" />
            <datalist id="bedrock-models">
              {models.data?.items.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
            </datalist>
          </Field>
          {!ro && (
            <div className="flex flex-wrap items-center gap-2">
              <Button variant="primary" icon={<Save className="h-4 w-4" />} loading={save.isPending} onClick={() => save.mutate()}>{t("common.save")}</Button>
              <Button variant="secondary" icon={<FlaskConical className="h-4 w-4" />} loading={test.isPending} onClick={() => test.mutate()}>{t("settings.aiTest")}</Button>
            </div>
          )}
          {test.data && (
            <p className="flex items-center gap-1.5 rounded-lg bg-ok/10 px-3 py-2 text-xs text-ok">
              <CheckCircle2 className="h-4 w-4" /> {t("ai.settings.testOk", { model: test.data.model_id, ms: test.data.latency_ms })}
            </p>
          )}
          {test.error && <p className="break-words rounded-lg bg-bad/10 px-3 py-2 text-xs text-bad">{errMsg(test.error)}</p>}
        </fieldset>
      </Card>
      <Card>
        <CardHeader icon={<BarChart3 className="h-4 w-4" />} title={t("ai.settings.budgets")} subtitle={t("ai.settings.budgetsHint")} />
        <fieldset disabled={ro} className="space-y-4 p-5">
          <Field label={t("ai.settings.daily")} hint={t("ai.settings.dailyHint")}>
            <Input type="number" min={1000} step={10000} value={f.daily_token_budget} onChange={(e) => set("daily_token_budget", Math.max(1000, Number(e.target.value) || 0))} />
          </Field>
          <Field label={t("ai.settings.job")} hint={t("ai.settings.jobHint")}>
            <Input type="number" min={1000} step={10000} value={f.job_token_budget} onChange={(e) => set("job_token_budget", Math.max(1000, Number(e.target.value) || 0))} />
          </Field>
          <div>
            <div className="mb-1 flex justify-between text-xs text-fg-2">
              <span>{t("ai.settings.today")}</span>
              <span className="font-mono">{fmtCompact(used, locale)} / {fmtCompact(f.daily_token_budget, locale)}</span>
            </div>
            <div className="h-2 overflow-hidden rounded-full bg-line">
              <div className={cn("h-full rounded-full", dayPct >= 80 ? "bg-warn" : "bg-accent-2")} style={{ width: `${dayPct}%` }} />
            </div>
          </div>
        </fieldset>
      </Card>
    </div>
  );
}

function UsageCard() {
  const { t, locale } = useI18n();
  const q = useQuery({ queryKey: ["ai-usage", 30], queryFn: () => api.ai.usage(30) });
  const days = q.data?.days ?? [];
  const totalIn = days.reduce((s, d) => s + d.input, 0);
  const cacheRead = days.reduce((s, d) => s + d.cache_read, 0);
  const cacheRate = totalIn + cacheRead ? Math.round((100 * cacheRead) / (totalIn + cacheRead)) : 0;
  return (
    <Card>
      <CardHeader icon={<BarChart3 className="h-4 w-4" />} title={t("ai.settings.usage")} subtitle={t("ai.settings.usageHint", { rate: cacheRate })} />
      <div className="p-4">
        {q.isPending ? <LoadingBlock rows={3} /> : days.length < 1 ? (
          <EmptyState className="py-8" title={t("ai.settings.noUsage")} />
        ) : (
          <>
            <AreaChart
              labels={days.map((d) => fmtDate(d.date, locale, false))}
              formatY={(v) => fmtCompact(v, locale)}
              series={[
                { key: "used", label: t("ai.settings.consumed"), color: "rgb(var(--accent-2))", values: days.map((d) => d.input + d.output) },
                { key: "saved", label: t("ai.settings.savedSeries"), color: "rgb(var(--ok))", values: days.map((d) => d.saved) },
              ]}
            />
            <div className="mt-3 flex flex-wrap gap-2">
              {q.data?.by_feature.map((f) => (
                <Badge key={f.feature} tone="violet">{t(`ai.feature.${f.feature}` as TKey)} · {fmtCompact(f.tokens, locale)} · {f.calls}×</Badge>
              ))}
            </div>
          </>
        )}
      </div>
    </Card>
  );
}

function GuardrailsCard() {
  const { t } = useI18n();
  const q = useQuery({ queryKey: ["ai-guardrails"], queryFn: api.ai.guardrails });
  const g = q.data;
  return (
    <Card>
      <CardHeader icon={<ShieldCheck className="h-4 w-4 text-ok" />} title={t("settings.aiGuardrails")} subtitle={t("ai.settings.guardrailsHint")} />
      <div className="space-y-4 p-5 text-sm">
        <ul className="space-y-2 text-fg-2">
          <li className="flex gap-2"><Lock className="mt-0.5 h-4 w-4 shrink-0 text-ok" /> {t("ai.settings.g.noWrite")}</li>
          <li className="flex gap-2"><EyeOff className="mt-0.5 h-4 w-4 shrink-0 text-ok" /> {t("ai.settings.g.masking")}</li>
          <li className="flex gap-2"><ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-ok" /> {t("ai.settings.g.human")}</li>
          <li className="flex gap-2"><ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-ok" /> {t("ai.settings.g.untrusted")}</li>
        </ul>
        {g && (
          <>
            <div>
              <div className="label mb-1.5">{t("ai.settings.sensitive")}</div>
              {g.sensitive_dimensions.length ? (
                <div className="flex flex-wrap gap-1">{g.sensitive_dimensions.map((d) => <Badge key={d} tone="warn"><EyeOff className="h-3 w-3" /> {d}</Badge>)}</div>
              ) : <p className="text-xs text-fg-3">{t("ai.settings.noSensitive")}</p>}
            </div>
            <div>
              <div className="label mb-1.5">{t("ai.settings.tools", { n: g.tools.length })}</div>
              <ul className="max-h-56 space-y-1 overflow-y-auto">
                {g.tools.map((tool) => (
                  <li key={tool.name} className="flex items-start gap-2 text-xs">
                    <Wrench className="mt-0.5 h-3 w-3 shrink-0 text-fg-3" />
                    <span className="flex-1"><span className="font-mono text-fg">{tool.name}</span> <span className="text-fg-3">— {tool.description}</span></span>
                    {tool.read_only ? <Badge tone="ok">{t("ai.settings.readOnly")}</Badge> : <Badge tone="violet">{t("ai.settings.planOnly")}</Badge>}
                  </li>
                ))}
              </ul>
            </div>
          </>
        )}
      </div>
    </Card>
  );
}
