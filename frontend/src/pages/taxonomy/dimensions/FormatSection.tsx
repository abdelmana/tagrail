import { useMutation, useQuery } from "@tanstack/react-query";
import { CheckCircle2, ListChecks, Sparkles, XCircle } from "lucide-react";
import { useDeferredValue, useState } from "react";
import { AiButton, TokenChip } from "../../../components/ai/kit";
import { Button } from "../../../components/ui/Button";
import { Card, CardHeader } from "../../../components/ui/Card";
import { Field, Input, Segmented, Select } from "../../../components/ui/Field";
import { ConfirmButton } from "../../../components/ui/Layout";
import { Skeleton } from "../../../components/ui/States";
import { useI18n, type TKey } from "../../../i18n";
import { api, type CasePolicy, type ValueType } from "../../../lib/api";
import { useAuth } from "../../../lib/auth-context";
import { cn } from "../../../lib/cn";
import { fmtNumber, fmtPct } from "../../../lib/format";
import { errMsg, useToast } from "../../../lib/toast-context";
import { CASE_POLICIES, FORMAT_PRESETS, PATTERN_EXAMPLES } from "./formatPresets";

export interface FormatValue {
  value_type: ValueType;
  pattern: string | null;
  case_policy: CasePolicy;
}

/** Format tiles + live preview against real inventory values. Used by the dimension page and the wizard. */
export function FormatEditor({
  value,
  onChange,
  keys,
  dimensionId,
  disabled,
}: {
  value: FormatValue;
  onChange: (v: FormatValue) => void;
  keys: string[];
  dimensionId?: string;
  disabled?: boolean;
}) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const deferred = useDeferredValue(value);
  const [accountId, setAccountId] = useState("");
  const facets = useQuery({ queryKey: ["facets"], queryFn: () => api.inventory.facets(), enabled: can("inventory:read") });
  const preview = useQuery({
    queryKey: ["format-preview", keys, dimensionId, deferred, accountId],
    queryFn: () => api.taxonomy.formatPreview({ ...deferred, pattern: deferred.value_type === "regex" ? deferred.pattern : null, keys,
      dimension_id: dimensionId, account_id: accountId || undefined }),
    enabled: keys.length > 0 && (deferred.value_type !== "regex" || !!deferred.pattern),
    placeholderData: (p) => p,
    staleTime: 60_000,
  });
  const p = preview.data;
  const total = p ? p.resources_pass + p.resources_fail : 0;
  const [showAll, setShowAll] = useState(false);
  const samples = p ? (showAll ? p.samples_fail : p.samples_fail.slice(0, 12)) : [];
  const hidden = p ? p.distinct_fail - samples.length : 0;

  return (
    <div className="space-y-5">
      <div role="radiogroup" className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
        {FORMAT_PRESETS.map((f) => (
          <button
            key={f.id}
            type="button"
            role="radio"
            aria-checked={value.value_type === f.id}
            disabled={disabled}
            onClick={() => onChange({ ...value, value_type: f.id })}
            className={cn(
              "rounded-xl border p-3 text-left transition disabled:cursor-not-allowed",
              value.value_type === f.id ? "border-accent bg-accent/10 ring-1 ring-accent" : "border-line-strong hover:border-accent/60",
            )}
          >
            <div className="text-sm font-medium">{t(`valueType.${f.id}` as TKey)}</div>
            <div className="mt-0.5 text-xs text-fg-2">{t(`dimensions.fmt.${f.id}` as TKey)}</div>
            <div className="mt-1.5 truncate font-mono text-xs text-fg-3">{f.example}</div>
          </button>
        ))}
      </div>

      {value.value_type === "regex" && (
        <Field label={t("taxonomy.pattern")} hint={t("taxonomy.patternHint")} error={p?.error ?? undefined}>
          <Input className="font-mono" disabled={disabled} value={value.pattern ?? ""} maxLength={512}
            onChange={(e) => onChange({ ...value, pattern: e.target.value })} placeholder="^[A-Z]{3}-\d{4}$" />
          <div className="flex flex-wrap gap-1.5 pt-1">
            {PATTERN_EXAMPLES.map((ex) => (
              <button key={ex.key} type="button" disabled={disabled} onClick={() => onChange({ ...value, pattern: ex.pattern })}
                className="rounded-md border border-line-strong px-2 py-1 text-xs text-fg-2 hover:border-accent/60 hover:text-fg">
                {t(`dimensions.pattern.${ex.key}` as TKey)} <span className="font-mono text-fg-3">{ex.pattern}</span>
              </button>
            ))}
          </div>
        </Field>
      )}

      <div className="flex flex-wrap items-center gap-3">
        <span className="text-sm text-fg-2">{t("taxonomy.casePolicy")}</span>
        <Segmented size="sm" value={value.case_policy} onChange={(v) => !disabled && onChange({ ...value, case_policy: v })}
          options={CASE_POLICIES.map((c) => ({ value: c, label: t(`dimensions.case.${c}` as TKey) }))} />
      </div>

      <div aria-live="polite" className="rounded-xl border border-line-strong bg-panel-2 p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="label flex items-center gap-2"><ListChecks className="h-4 w-4" /> {t("dimensions.livePreview")}</div>
          {(facets.data?.accounts.length ?? 0) > 1 && (
            <Select className="h-8 w-auto text-xs" value={accountId} onChange={(e) => setAccountId(e.target.value)} aria-label={t("inventory.allAccounts")}>
              <option value="">{t("inventory.allAccounts")}</option>
              {facets.data?.accounts.map((a) => <option key={a.value} value={a.value}>{a.label ?? a.value} ({fmtNumber(a.count, locale)})</option>)}
            </Select>
          )}
        </div>
        {keys.length === 0 ? (
          <p className="text-sm text-fg-2">{t("dimensions.previewNoKey")}</p>
        ) : !p ? (
          <Skeleton className="h-10" />
        ) : p.error ? (
          <p className="text-sm text-bad">{p.error}</p>
        ) : total === 0 ? (
          <p className="text-sm text-fg-2">{t("taxonomy.observedEmptyText")}</p>
        ) : (
          <>
            <div className="flex flex-wrap gap-x-6 gap-y-1 text-sm">
              <span className="flex items-center gap-1.5 text-ok"><CheckCircle2 className="h-4 w-4" />{t("dimensions.pass", { n: fmtNumber(p.resources_pass, locale), pct: fmtPct((100 * p.resources_pass) / total, locale) })}</span>
              <span className="flex items-center gap-1.5 text-bad"><XCircle className="h-4 w-4" />{t("dimensions.fail", { n: fmtNumber(p.resources_fail, locale), d: p.distinct_fail })}</span>
            </div>
            {p.samples_fail.length > 0 && (
              <div className="mt-3 flex flex-wrap gap-1.5">
                {samples.map((s) => (
                  <span key={s.value} className="rounded-md border border-bad/40 bg-bad/10 px-2 py-0.5 font-mono text-xs text-fg">
                    {s.value || "∅"} <span className="text-fg-2">{fmtNumber(s.count, locale)}</span>
                  </span>
                ))}
                {hidden > 0 && (showAll ? (
                  <span className="px-1 py-0.5 text-xs text-fg-3">{t("dimensions.moreFailing", { n: hidden })}</span>
                ) : (
                  <button type="button" onClick={() => setShowAll(true)} className="rounded-md border border-line-strong px-2 py-0.5 text-xs text-accent hover:border-accent/50">
                    {t("dimensions.showMoreFailing", { n: hidden })}
                  </button>
                ))}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}

export function FormatSection({
  dim,
  keys,
  onSave,
}: {
  dim: { id: string; value_type: ValueType; pattern: string | null; case_policy: CasePolicy; sensitive?: boolean };
  keys: string[];
  onSave: (v: FormatValue) => Promise<unknown>;
}) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const initial: FormatValue = { value_type: dim.value_type, pattern: dim.pattern, case_policy: dim.case_policy };
  const [draft, setDraft] = useState<FormatValue>(initial);
  const dirty = draft.value_type !== initial.value_type || (draft.pattern ?? "") !== (initial.pattern ?? "") || draft.case_policy !== initial.case_policy;
  const ai = useMutation({
    mutationFn: () => api.ai.proposeFormat(dim.id, locale),
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const proposal = ai.data;

  return (
    <Card id="dim-format" className="scroll-mt-24">
      <CardHeader
        title={t("dimensions.formatTitle")}
        subtitle={t("dimensions.formatHint")}
        actions={can("taxonomy:write") && (
          <div className="flex items-center gap-2">
            {!dim.sensitive && (
              <AiButton size="sm" variant="aiSoft" loading={ai.isPending} onClick={() => ai.mutate()}>{t("ai.ref.proposeFormat")}</AiButton>
            )}
            <ConfirmButton size="sm" variant="primary" disabled={!dirty} title={t("dimensions.applyFormat")} message={t("dimensions.applyFormatText")}
              onConfirm={async () => { await onSave({ ...draft, pattern: draft.value_type === "regex" ? draft.pattern : null }); }}>
              {t("dimensions.applyFormat")}
            </ConfirmButton>
          </div>
        )}
      />
      <div className="space-y-4 p-5">
        {proposal && (
          <div className="rounded-xl border border-accent-2/35 bg-accent-2/5 p-3 text-sm">
            <div className="mb-1 flex items-center gap-1.5 text-2xs font-medium text-accent-2"><Sparkles className="h-3.5 w-3.5" /> {t("ai.draft.title")}</div>
            <code className="block break-all rounded bg-panel px-2 py-1 font-mono text-xs">{proposal.pattern}</code>
            <p className="mt-1.5 text-xs text-fg-2">{proposal.explanation}</p>
            <p className="mt-1.5 text-xs">
              <span className="text-ok">{t("dimensions.pass", { n: fmtNumber(proposal.preview.resources_pass, locale), pct: fmtPct(
                proposal.preview.resources_pass + proposal.preview.resources_fail ? 100 * proposal.preview.resources_pass / (proposal.preview.resources_pass + proposal.preview.resources_fail) : null, locale) })}</span>
              {" · "}
              <span className={proposal.preview.resources_fail ? "text-warn" : "text-fg-3"}>{t("dimensions.fail", { n: fmtNumber(proposal.preview.resources_fail, locale), d: proposal.preview.distinct_fail })}</span>
            </p>
            {proposal.preview.samples_fail.length > 0 && (
              <p className="mt-1 truncate font-mono text-2xs text-fg-3">{proposal.preview.samples_fail.slice(0, 3).map((s) => s.value).join(", ")}</p>
            )}
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <Button size="xs" variant="ai" onClick={() => { setDraft({ value_type: "regex", pattern: proposal.pattern, case_policy: proposal.case_policy }); ai.reset(); }}>
                {t("ai.ref.useFormat")}
              </Button>
              <Button size="xs" variant="ghost" onClick={() => ai.reset()}>{t("ai.draft.reject")}</Button>
              <TokenChip usage={proposal.usage} className="ml-auto" />
            </div>
          </div>
        )}
        <FormatEditor value={draft} onChange={setDraft} keys={keys} dimensionId={dim.id} disabled={!can("taxonomy:write")} />
      </div>
    </Card>
  );
}
