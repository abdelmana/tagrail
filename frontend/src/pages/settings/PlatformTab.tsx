import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Save } from "lucide-react";
import { useState } from "react";
import { Button } from "../../components/ui/Button";
import { Card, CardHeader } from "../../components/ui/Card";
import { ChipsInput, Field, Input, Toggle } from "../../components/ui/Field";
import { ErrorState, LoadingBlock } from "../../components/ui/States";
import { useI18n } from "../../i18n";
import { api, type PlatformSettings } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { errMsg, useToast } from "../../lib/toast-context";
import { cn } from "../../lib/cn";
import { fmtDate, fmtNumber, fmtPct } from "../../lib/format";
import { IacRulesCard } from "./IacRulesCard";

function globMatch(pattern: string, value: string): boolean {
  const re = new RegExp(`^${pattern.toLowerCase().replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".")}$`);
  return re.test(value.toLowerCase());
}

export function PlatformTab() {
  const q = useQuery({ queryKey: ["platform-settings"], queryFn: api.settings.platform });
  if (q.isError) return <ErrorState error={q.error} />;
  if (q.isPending) return <LoadingBlock rows={6} />;
  return <PlatformForm initial={q.data} />;
}

function PlatformForm({ initial }: { initial: PlatformSettings }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [f, setF] = useState(initial);
  const set = <K extends keyof PlatformSettings>(k: K, v: PlatformSettings[K]) => setF((x) => ({ ...x, [k]: v }));
  const ro = !can("settings:write");
  const facets = useQuery({ queryKey: ["facets"], queryFn: () => api.inventory.facets(), enabled: can("inventory:read") });
  // Types still in the inventory that an exclusion looks meant to cover (exact match only, no implicit prefix).
  const nearMisses = (facets.data?.resource_types ?? []).flatMap((rt) => {
    if (f.excluded_types.some((e) => globMatch(e, rt.value))) return [];
    const entry = f.excluded_types.find((e) => !e.includes("*") && rt.value.startsWith(e));
    return entry ? [{ entry, type: rt.value, count: rt.count }] : [];
  });
  const save = useMutation({
    mutationFn: () => api.settings.savePlatform({ ...f, scan_cron: f.scan_cron?.trim() || null }),
    onSuccess: (d) => {
      setF(d);
      const msgs = [
        d.hidden_resources ? t("settings.excludedHidden", { n: d.hidden_resources }) : null,
        d.iac ? t("iac.reclassified", { iac: fmtNumber(d.iac.iac, locale), manual: fmtNumber(d.iac.manual, locale), unknown: fmtNumber(d.iac.unknown, locale) }) : null,
        d.reevaluated ? t("settings.reevaluated", { before: fmtPct(d.reevaluated.rate_before, locale), after: fmtPct(d.reevaluated.rate_after, locale) }) : null,
      ].filter(Boolean);
      toast.push(msgs.length ? msgs.join(" ") : t("common.saved"), "ok");
      if (msgs.length) qc.invalidateQueries();
      else qc.invalidateQueries({ queryKey: ["platform-settings"] });
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  // Kill switch: applied immediately through its own audited endpoint, independently of the form's Save.
  const pause = useMutation({
    mutationFn: (paused: boolean) => api.settings.setAutopilotPause(paused),
    onSuccess: (d) => {
      setF((x) => ({ ...x, autopilot_paused: d.autopilot_paused, autopilot_paused_by: d.autopilot_paused_by, autopilot_paused_at: d.autopilot_paused_at }));
      toast.push(t(d.autopilot_paused ? "settings.autopilotPausedToast" : "settings.autopilotResumedToast"), d.autopilot_paused ? "info" : "ok");
      qc.invalidateQueries({ queryKey: ["platform-settings"] });
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card>
        <CardHeader title={t("settings.general")} />
        <fieldset disabled={ro} className="space-y-4 p-5">
          <Field label={t("settings.orgName")}><Input value={f.organization_name} onChange={(e) => set("organization_name", e.target.value)} /></Field>
          <Field label={t("settings.scanCron")} hint={t("settings.scanCronHint", { tz: f.scheduler_timezone ?? "UTC" })}><Input className="font-mono" value={f.scan_cron ?? ""} onChange={(e) => set("scan_cron", e.target.value)} placeholder="0 6 * * *" /></Field>
          <div className="grid grid-cols-2 gap-4">
            <Field label={t("settings.retention")}><Input type="number" min={7} max={3650} value={f.retention_days} onChange={(e) => set("retention_days", Number(e.target.value))} /></Field>
            <Field label={t("settings.parallel")} hint={t("settings.parallelHint")}><Input type="number" min={1} max={16} value={f.max_parallel_accounts} onChange={(e) => set("max_parallel_accounts", Number(e.target.value))} /></Field>
          </div>
        </fieldset>
      </Card>
      <Card>
        <CardHeader title={t("settings.governance")} />
        <div className="space-y-4 p-5">
          <div className={cn("rounded-lg border p-3", f.autopilot_paused ? "border-warn/40 bg-warn/10" : "border-line")}>
            <Toggle disabled={ro || pause.isPending} checked={!!f.autopilot_paused} onChange={(v) => pause.mutate(v)} label={t("settings.autopilotPause")} hint={t("settings.autopilotPauseHint")} />
            {f.autopilot_paused && f.autopilot_paused_at && (
              <p className="mt-2 text-2xs text-warn">{t("settings.autopilotPausedSince", { at: fmtDate(f.autopilot_paused_at, locale), by: f.autopilot_paused_by ?? "?" })}</p>
            )}
          </div>
          <Toggle disabled={ro} checked={f.four_eyes} onChange={(v) => set("four_eyes", v)} label={t("settings.fourEyes")} hint={t("settings.fourEyesHint")} />
          <Toggle disabled={ro} checked={f.attribution_enabled} onChange={(v) => set("attribution_enabled", v)} label={t("settings.attribution")} hint={t("settings.attributionHint")} />
          <Toggle disabled={ro} checked={f.config_relationships ?? true} onChange={(v) => set("config_relationships", v)} label={t("settings.configLinks")} hint={t("settings.configLinksHint")} />
          <Field label={t("settings.attributionMax")}><Input disabled={ro} type="number" min={0} max={500} value={f.attribution_max_per_scan} onChange={(e) => set("attribution_max_per_scan", Number(e.target.value))} /></Field>
          <fieldset disabled={ro} className="border-t border-line pt-4">
            <legend className="text-sm font-medium">{t("settings.applyGuards")}</legend>
            <p className="mb-3 text-2xs text-fg-3">{t("settings.applyGuardsHint")}</p>
            <div className="grid gap-4 sm:grid-cols-3">
              <Field label={t("settings.deniedMin")} hint={t("settings.deniedMinHint")}><Input type="number" min={3} max={1000} value={f.apply_denied_min_attempts ?? 10} onChange={(e) => set("apply_denied_min_attempts", Number(e.target.value))} /></Field>
              <Field label={t("settings.deniedRate")} hint={t("settings.deniedRateHint")}><Input type="number" min={10} max={100} value={f.apply_denied_max_rate_pct ?? 50} onChange={(e) => set("apply_denied_max_rate_pct", Number(e.target.value))} /></Field>
              <Field label={t("settings.connErrors")} hint={t("settings.connErrorsHint")}><Input type="number" min={1} max={20} value={f.apply_max_connection_errors ?? 3} onChange={(e) => set("apply_max_connection_errors", Number(e.target.value))} /></Field>
              <Field label={t("settings.rollbackWorkers")} hint={t(f.sqlite === false ? "settings.rollbackWorkersOff" : "settings.rollbackWorkersHint", { n: Math.min(f.rollback_sqlite_workers ?? 2, f.max_parallel_accounts) })}>
                <Input type="number" min={1} max={4} disabled={f.sqlite === false} value={f.rollback_sqlite_workers ?? 2} onChange={(e) => set("rollback_sqlite_workers", Number(e.target.value))} />
              </Field>
              <Field label={t("settings.previewRate")} hint={t("settings.previewRateHint")}><Input type="number" min={1} max={120} value={f.rollback_preview_per_minute ?? 10} onChange={(e) => set("rollback_preview_per_minute", Number(e.target.value))} /></Field>
            </div>
          </fieldset>
        </div>
      </Card>
      <Card className="lg:col-span-2">
        <CardHeader title={t("settings.scope")} subtitle={t("settings.scopeHint")} />
        <fieldset disabled={ro} className="grid gap-4 p-5 md:grid-cols-2 xl:grid-cols-4">
          <div className="space-y-2">
            <Field label={t("settings.excludedTypes")} hint={t("settings.excludedTypesHint")}><ChipsInput mono value={f.excluded_types} onChange={(v) => set("excluded_types", v)} /></Field>
            {!ro && nearMisses.map((m) => (
              <div key={m.type} className="flex items-start gap-2 rounded-lg border border-warn/30 bg-warn/10 px-2.5 py-1.5 text-2xs text-warn">
                <span className="flex-1">{t("settings.excludedNearMiss", { entry: m.entry, type: m.type, n: fmtNumber(m.count, locale) })}</span>
                <button type="button" className="shrink-0 font-semibold underline" onClick={() => set("excluded_types", [...f.excluded_types, m.type])}>{t("settings.excludedAdd")}</button>
              </div>
            ))}
          </div>
          <Field label={t("settings.excludedArns")} hint="arn:aws:s3:::cdk-*"><ChipsInput mono value={f.excluded_arn_patterns} onChange={(v) => set("excluded_arn_patterns", v)} /></Field>
          <Field label={t("settings.ignoredPrefixes")} hint="aws:, kubernetes.io/"><ChipsInput mono value={f.ignored_tag_prefixes} onChange={(v) => set("ignored_tag_prefixes", v)} /></Field>
          <Field label={t("settings.emptyValues")} hint={t("settings.emptyValuesHint")}><ChipsInput mono value={(f.empty_values ?? []).filter(Boolean)} onChange={(v) => set("empty_values", v)} /></Field>
          <Field label={t("settings.copilotProtected")} hint={t("settings.copilotProtectedHint")}><ChipsInput mono value={f.copilot_protected_keys ?? []} onChange={(v) => set("copilot_protected_keys", v)} /></Field>
        </fieldset>
        {[...f.excluded_types, ...f.excluded_arn_patterns].length > 0 && (
          <fieldset disabled={ro} className="border-t border-line p-5">
            <legend className="sr-only">{t("settings.exclusionReasons")}</legend>
            <div className="mb-1 text-sm font-medium">{t("settings.exclusionReasons")}</div>
            <p className="mb-3 text-2xs text-fg-3">{t("settings.exclusionReasonsHint")}</p>
            <div className="grid gap-2 md:grid-cols-2">
              {[...f.excluded_types, ...f.excluded_arn_patterns].map((p) => (
                <label key={p} className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] items-center gap-2">
                  <span className="truncate font-mono text-xs text-fg-2" title={p}>{p}</span>
                  <Input className="h-8 text-xs" maxLength={300} placeholder={t("settings.exclusionReasonPh")} value={f.exclusion_reasons?.[p] ?? ""}
                    onChange={(e) => set("exclusion_reasons", { ...(f.exclusion_reasons ?? {}), [p]: e.target.value })} />
                </label>
              ))}
            </div>
          </fieldset>
        )}
      </Card>
      <IacRulesCard rules={f.iac_rules ?? []} defaults={f.iac_default_rules ?? []} readOnly={ro} onChange={(v) => set("iac_rules", v)} />
      {!ro && (
        <div className="lg:col-span-2">
          <Button variant="primary" icon={<Save className="h-4 w-4" />} loading={save.isPending} onClick={() => save.mutate()}>{t("common.save")}</Button>
        </div>
      )}
    </div>
  );
}
