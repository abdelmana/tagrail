import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, ChevronDown, Columns3, SlidersHorizontal, Wand2 } from "lucide-react";
import { useState } from "react";
import { Badge } from "../../../components/ui/Badge";
import { Button } from "../../../components/ui/Button";
import { Card, CardHeader } from "../../../components/ui/Card";
import { Field, Input, Segmented, Select, Toggle } from "../../../components/ui/Field";
import { useI18n } from "../../../i18n";
import { api, type ImportRole, type ImportStructure, type ImportTransforms, type ValueImport } from "../../../lib/api";
import { cn } from "../../../lib/cn";
import { fmtNumber } from "../../../lib/format";
import { useAi } from "../../../lib/ai-context";
import { errMsg, useToast } from "../../../lib/toast-context";
import { AiAnalysisCard } from "./AiAnalysisCard";

const ROLES: ImportRole[] = ["value", "label", "parent", "description", "aliases"];

/** Step 2: the AI reading first; the manual mapping (table, columns, clean-up) stays available, folded. */
export function StructureStep({ imp, ro, onNext }: { imp: ValueImport; ro: boolean; onNext: () => void }) {
  const { t } = useI18n();
  const { enabled } = useAi();
  const st = imp.structure as ImportStructure;
  const [open, setOpen] = useState(!enabled || imp.dimension.sensitive);
  return (
    <div className="space-y-4">
      <AiAnalysisCard imp={imp} ro={ro} />
      <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center gap-2 rounded-xl border border-line px-4 py-3 text-left text-sm text-fg-2 hover:border-accent/40 hover:text-fg">
        <SlidersHorizontal className="h-4 w-4" /> {t("valueImport.manual")}
        <ChevronDown className={cn("ml-auto h-4 w-4 transition", open && "rotate-180")} />
      </button>
      <ManualStructure key={JSON.stringify([st.table, st.header, st.as_list, st.mapping, st.transforms])} imp={imp} ro={ro} open={open} onNext={onNext} />
    </div>
  );
}

function ManualStructure({ imp, ro, open, onNext }: { imp: ValueImport; ro: boolean; open: boolean; onNext: () => void }) {
  const { t, locale } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const st = imp.structure as ImportStructure;
  const [mapping, setMapping] = useState(st.mapping);
  const [tf, setTf] = useState<ImportTransforms>(st.transforms);
  const dirty = JSON.stringify(mapping) !== JSON.stringify(st.mapping) || JSON.stringify(tf) !== JSON.stringify(st.transforms);

  const save = useMutation({
    mutationFn: (body: Parameters<typeof api.valueImports.structure>[1]) => api.valueImports.structure(imp.id, body),
    onSuccess: (d) => {
      qc.setQueryData(["value-import", imp.id], d);
      setMapping(d.structure!.mapping);
      setTf(d.structure!.transforms);
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const setT = <K extends keyof ImportTransforms>(k: K, v: ImportTransforms[K]) => setTf((x) => ({ ...x, [k]: v }));
  const examples = (col: number | null) => (col == null ? [] : st.rows.map((r) => r[col]).filter(Boolean).slice(0, 3));
  const mapped = new Map(ROLES.filter((r) => mapping[r] != null).map((r) => [mapping[r] as number, r]));

  return (
    <div className="space-y-4">
      {open && <>
      <Card>
        <CardHeader icon={<Columns3 className="h-4 w-4" />} title={t("valueImport.detected")}
          subtitle={t("valueImport.detectedHint", {
            format: t(`valueImport.format.${st.format ?? "list"}`), rows: fmtNumber(st.row_count, locale),
            sep: st.delimiter === "\t" ? "TAB" : st.delimiter ?? "—", enc: st.encoding ?? "UTF-8",
          })} />
        <div className="space-y-4 p-5">
          {st.tables.length > 1 && (
            <div role="radiogroup" aria-label={t("valueImport.tables")} className="grid gap-2 md:grid-cols-2">
              {st.tables.map((tb, i) => (
                <button key={tb.name} type="button" role="radio" aria-checked={i === st.table} disabled={ro || save.isPending}
                  onClick={() => save.mutate({ table: i })}
                  className={cn("rounded-xl border p-3 text-left transition", i === st.table ? "border-accent bg-accent/10" : "border-line hover:border-accent/40")}>
                  <div className="font-mono text-xs">{tb.name}</div>
                  <div className="mt-0.5 text-xs text-fg-3">{t("valueImport.tableInfo", { rows: tb.count, cols: tb.columns })}</div>
                </button>
              ))}
            </div>
          )}
          <div className="grid gap-4 md:grid-cols-2">
            <Toggle disabled={ro || save.isPending} checked={st.header} onChange={(v) => save.mutate({ header: v })} label={t("valueImport.header")} hint={t("valueImport.headerHint")} />
            <Toggle disabled={ro || save.isPending} checked={st.as_list} onChange={(v) => save.mutate({ as_list: v })} label={t("valueImport.asList")} hint={t("valueImport.asListHint")} />
          </div>
        </div>
      </Card>

      <Card>
        <CardHeader icon={<Wand2 className="h-4 w-4" />} title={t("valueImport.mapping")} subtitle={t("valueImport.mappingHint")} />
        <div className="grid gap-4 p-5 md:grid-cols-2 xl:grid-cols-3">
          {ROLES.map((role) => (
            <Field key={role} label={<span className="flex items-center gap-2">{t(`valueImport.role.${role}`)}{role === "value" && <span className="text-bad">*</span>}
              {mapping[role] != null && st.confidence[role] != null && st.mapping[role] === mapping[role] && (
                <Badge tone={(st.confidence[role] ?? 0) >= 0.7 ? "ok" : "warn"} className="font-mono">{Math.round((st.confidence[role] ?? 0) * 100)} %</Badge>
              )}</span>}
              hint={examples(mapping[role]).join(" · ") || undefined}>
              <Select disabled={ro} value={mapping[role] ?? ""} onChange={(e) => setMapping((m) => ({ ...m, [role]: e.target.value === "" ? null : Number(e.target.value) }))}>
                {role !== "value" && <option value="">{t("valueImport.none")}</option>}
                {st.columns.map((c, i) => <option key={i} value={i}>{c}</option>)}
              </Select>
            </Field>
          ))}
        </div>
        <div className="grid gap-4 border-t border-line p-5 md:grid-cols-2 xl:grid-cols-4">
          <Field label={t("valueImport.tfCase")}>
            <Segmented size="sm" value={tf.case} onChange={(v) => setT("case", v)} options={[
              { value: "keep", label: t("valueImport.caseKeep") }, { value: "lower", label: "abc" }, { value: "upper", label: "ABC" },
            ]} />
          </Field>
          <Field label={t("valueImport.tfSplit")} hint={t("valueImport.tfSplitHint")}><Input disabled={ro} className="font-mono" maxLength={16} value={tf.split} onChange={(e) => setT("split", e.target.value)} placeholder="|" /></Field>
          <Field label={t("valueImport.tfPrefix")}><Input disabled={ro} className="font-mono" maxLength={16} value={tf.strip_prefix} onChange={(e) => setT("strip_prefix", e.target.value)} /></Field>
          <Field label={t("valueImport.tfSuffix")}><Input disabled={ro} className="font-mono" maxLength={16} value={tf.strip_suffix} onChange={(e) => setT("strip_suffix", e.target.value)} /></Field>
          <Field className="md:col-span-2 xl:col-span-4" label={t("valueImport.tfExtract")} hint={t("valueImport.tfExtractHint")}>
            <Input disabled={ro} className="font-mono" maxLength={120} value={tf.extract ?? ""} onChange={(e) => setT("extract", e.target.value)} placeholder="- (\w+)$" />
          </Field>
          <div className="md:col-span-2 xl:col-span-4">
            <Toggle disabled={ro} checked={tf.collapse_spaces} onChange={(v) => setT("collapse_spaces", v)} label={t("valueImport.tfSpaces")} />
          </div>
        </div>
      </Card>

      <Card>
        <CardHeader title={t("valueImport.preview")} subtitle={t("valueImport.previewHint", { n: Math.min(st.rows.length, st.row_count) })} />
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-panel-2">
              <tr>
                {st.columns.map((c, i) => (
                  <th key={i} className={cn("label whitespace-nowrap px-3 py-2 text-left", mapped.has(i) && "text-accent")}>
                    {c}{mapped.has(i) && <Badge tone={mapped.get(i) === "value" ? "accent" : "info"} className="ml-2">{t(`valueImport.role.${mapped.get(i)!}`)}</Badge>}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {st.rows.map((r, n) => (
                <tr key={n} className="border-t border-line">
                  {st.columns.map((_, i) => <td key={i} className={cn("max-w-[260px] truncate px-3 py-1.5", mapped.has(i) ? "text-fg" : "text-fg-3", i === mapping.value && "font-mono")}>{r[i]}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      </>}

      <div className="flex justify-end gap-2">
        {dirty && !ro && (
          <Button variant="secondary" loading={save.isPending} onClick={() => save.mutate({ mapping, transforms: tf })}>{t("valueImport.recompute")}</Button>
        )}
        <Button variant="primary" icon={<ArrowRight className="h-4 w-4" />} disabled={dirty && !ro} onClick={onNext}>{t("valueImport.toReview")}</Button>
      </div>
    </div>
  );
}
