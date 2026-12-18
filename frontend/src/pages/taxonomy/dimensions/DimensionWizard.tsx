import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "../../../components/ui/Button";
import { ChipsInput, Field, Input, Segmented, Select, Textarea, Toggle } from "../../../components/ui/Field";
import { Modal } from "../../../components/ui/Modal";
import { LoadingBlock } from "../../../components/ui/States";
import { Stepper } from "../../../components/ui/Stepper";
import { useI18n, type TKey } from "../../../i18n";
import { api, type DimensionInput, type Severity } from "../../../lib/api";
import { fmtNumber } from "../../../lib/format";
import { errMsg, useToast } from "../../../lib/toast-context";
import { FormatEditor, type FormatValue } from "./FormatSection";
import { suggestKeyAliases } from "./observedGroups";
import { TriageTable } from "./TriageTable";
import { useTriage } from "./triageState";
import { useInvalidateReferential } from "./useDimension";

export function DimensionWizard({ initialKey, onClose, onCreated }: { initialKey?: string; onClose: () => void; onCreated: (id: string) => void }) {
  const { t, locale } = useI18n();
  const toast = useToast();
  const invalidate = useInvalidateReferential();
  const discover = useQuery({ queryKey: ["discover"], queryFn: api.taxonomy.discover });
  const [step, setStep] = useState(0);
  const [origin, setOrigin] = useState<"discovered" | "scratch">(initialKey ? "discovered" : "discovered");
  const [key, setKey] = useState(initialKey ?? "");
  const [label, setLabel] = useState(initialKey ?? "");
  const [description, setDescription] = useState("");
  const [required, setRequired] = useState(true);
  const [severity, setSeverity] = useState<Severity>("medium");
  const [keyAliases, setKeyAliases] = useState<string[] | null>(null);
  const [format, setFormat] = useState<FormatValue | null>(null);
  const [manual, setManual] = useState("");
  const [createdId, setCreatedId] = useState<string | null>(null);

  const candidates = (discover.data?.keys ?? []).filter((k) => !k.mapped_to);
  const selected = discover.data?.keys.find((k) => k.key === key);
  const suggestions = selected && origin === "discovered" ? suggestKeyAliases(selected, discover.data?.keys ?? []) : [];
  const aliases = keyAliases ?? suggestions.map((s) => s.key.key);
  const fmt: FormatValue = format ?? { value_type: selected && selected.distinct_values > 200 ? "free" : "enum", pattern: null, case_policy: "exact" };
  const keys = key ? [key, ...aliases] : [];

  const observed = useQuery({
    queryKey: ["observed-keys", keys],
    queryFn: () => api.taxonomy.observedByKeys(keys),
    enabled: step === 2 && keys.length > 0,
  });
  const triage = useTriage((observed.data?.items ?? []).filter((i) => i.value), []);
  const manualItems = manual.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
    const [value, desc] = l.split(/[;\t]/).map((s) => s?.trim());
    return { value, description: desc ?? "" };
  }).filter((i) => i.value);
  const manualMissing = manualItems.filter((m) => !m.description).length;
  const valueItems = [
    ...triage.adds.map((value) => ({ value, description: triage.descriptions[value].trim(), aliases: triage.aliasesOf(value) })),
    ...manualItems.filter((m) => !triage.adds.includes(m.value)).map((m) => ({ ...m, aliases: [] as string[] })),
  ];
  const missing = triage.missing.length + manualMissing;

  const create = useMutation({
    mutationFn: async () => {
      let id = createdId;
      if (!id) {
        const body: DimensionInput = {
          key: key.trim(), label: label.trim(), description: description.trim(), required, severity,
          value_type: fmt.value_type, pattern: fmt.value_type === "regex" ? fmt.pattern : null, case_policy: fmt.case_policy,
          aliases, applies_to: [], default_value: null, derive_from: null, parent_key: null, ai_hint: "", sort_order: 0, is_active: true,
          sensitive: false, enforcement: "strict",
          ignored_values: triage.ignored,
        };
        id = (await api.taxonomy.createDimension(body)).id;
        setCreatedId(id);
      }
      if (valueItems.length) await api.taxonomy.upsertValues(id, valueItems, "merge");
      return id;
    },
    onSuccess: (id) => {
      toast.push(t("wizard.created", { key }), "ok");
      invalidate(id);
      onCreated(id);
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });

  const canNext = step === 0 ? key.trim().length > 0 && !key.toLowerCase().startsWith("aws:") : step === 1 ? fmt.value_type !== "regex" || !!fmt.pattern : missing === 0;
  const isLast = step === 2;

  return (
    <Modal
      open
      onClose={onClose}
      size="xl"
      title={t("wizard.title")}
      subtitle={<Stepper current={step} steps={[t("wizard.s1"), t("wizard.s2"), t("wizard.s3")]} />}
      footer={
        <>
          {step === 2 && (
            <span className="mr-auto text-xs text-fg-2">
              {t("wizard.summary", { key, a: aliases.length, v: valueItems.length, va: valueItems.reduce((s, i) => s + i.aliases.length, 0) })}
              {missing > 0 && <span className="ml-2 text-bad">{t("dimensions.missingDescriptions", { n: missing })}</span>}
            </span>
          )}
          <Button variant="ghost" onClick={step === 0 ? onClose : () => setStep(step - 1)} disabled={!!createdId}>{step === 0 ? t("common.cancel") : t("wizard.back")}</Button>
          {isLast ? (
            <Button variant="primary" loading={create.isPending} disabled={!canNext} onClick={() => create.mutate()}>{createdId ? t("common.retry") : t("wizard.create")}</Button>
          ) : (
            <Button variant="primary" disabled={!canNext} onClick={() => setStep(step + 1)}>{t("common.next")}</Button>
          )}
        </>
      }
    >
      {step === 0 && (
        <div className="space-y-5">
          <Segmented value={origin} onChange={(v) => { setOrigin(v); setKeyAliases(null); }}
            options={[{ value: "discovered", label: t("wizard.fromDiscovered") }, { value: "scratch", label: t("wizard.fromScratch") }]} />
          {origin === "discovered" && (
            discover.isPending ? <LoadingBlock rows={2} /> : (
              <Field label={t("wizard.pickKey")} hint={t("wizard.pickKeyHint")}>
                <Select value={key} onChange={(e) => { setKey(e.target.value); setLabel(e.target.value); setKeyAliases(null); setFormat(null); triage.reset(); }}>
                  <option value="">—</option>
                  {candidates.map((k) => <option key={k.key} value={k.key}>{k.key} — {fmtNumber(k.count, locale)} ({k.coverage}%) · {k.distinct_values} {t("wizard.values")}</option>)}
                </Select>
              </Field>
            )
          )}
          <div className="grid gap-4 md:grid-cols-2">
            <Field label={t("taxonomy.key")} hint={t("taxonomy.keyHint")}><Input className="font-mono" value={key} maxLength={128} onChange={(e) => setKey(e.target.value)} /></Field>
            <Field label={t("taxonomy.label")}><Input value={label} onChange={(e) => setLabel(e.target.value)} /></Field>
          </div>
          <Field label={t("taxonomy.description")} hint={description.trim().length < 10 ? t("wizard.descriptionHint") : undefined}>
            <Textarea value={description} onChange={(e) => setDescription(e.target.value)} placeholder={t("dimensions.descriptionPh")} />
          </Field>
          {origin === "discovered" && suggestions.length > 0 && (
            <div className="rounded-xl border border-line-strong p-4">
              <div className="mb-2 text-sm font-medium">{t("wizard.aliasSuggestions")}</div>
              <ul className="space-y-1.5">
                {suggestions.map((s) => (
                  <li key={s.key.key}>
                    <label className="flex items-center gap-2 text-sm">
                      <input type="checkbox" className="accent-[rgb(var(--accent))]" checked={aliases.includes(s.key.key)}
                        onChange={(e) => setKeyAliases(e.target.checked ? [...aliases, s.key.key] : aliases.filter((a) => a !== s.key.key))} />
                      <span className="font-mono font-semibold">{s.key.key}</span>
                      <span className="text-fg-2">· {fmtNumber(s.key.count, locale)} {t("command.resources").toLowerCase()} · {t(`wizard.reason.${s.reason}` as TKey)}</span>
                    </label>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <Field label={t("dimensions.keyAliases")} hint={t("dimensions.keyAliasesHint")}><ChipsInput mono value={aliases} onChange={setKeyAliases} /></Field>
          <div className="flex flex-wrap items-center gap-6">
            <div className="w-56"><Toggle checked={required} onChange={setRequired} label={t("taxonomy.required")} /></div>
            <Segmented size="sm" value={severity} onChange={setSeverity} options={(["low", "medium", "high", "critical"] as const).map((s) => ({ value: s, label: t(`severity.${s}` as TKey) }))} />
          </div>
        </div>
      )}

      {step === 1 && <FormatEditor value={fmt} onChange={setFormat} keys={keys} />}

      {step === 2 && (
        <div className="space-y-4">
          <p className="rounded-lg bg-accent/10 px-3 py-2 text-sm text-fg-2">{t("dimensions.triageHint")}</p>
          {observed.isPending ? <LoadingBlock rows={5} /> : triage.groups.length > 0 && (
            <TriageTable triage={triage} closedList={fmt.value_type === "enum"} className="max-h-[45vh] overflow-y-auto" />
          )}
          <Field label={t("wizard.manual")} hint={t("wizard.manualHint")}>
            <Textarea className="min-h-[100px] font-mono text-xs" value={manual} onChange={(e) => setManual(e.target.value)} placeholder={"crm;CRM — gestion de la relation client\nbilling;Facturation des clients particuliers"} />
          </Field>
        </div>
      )}
    </Modal>
  );
}
