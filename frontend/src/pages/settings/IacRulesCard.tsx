import { useMutation } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Code2, Eye, Plus, RotateCcw, Trash2 } from "lucide-react";
import { Button, IconButton } from "../../components/ui/Button";
import { Card, CardHeader } from "../../components/ui/Card";
import { Input, Select } from "../../components/ui/Field";
import { useI18n, type TKey } from "../../i18n";
import { api, type IacRule } from "../../lib/api";
import { fmtNumber } from "../../lib/format";
import { errMsg, useToast } from "../../lib/toast-context";

const EMPTY: IacRule = { key: "", op: "equals", value: "", result: "iac", tool: "", source_key: "" };

export function IacRulesCard({ rules, defaults, readOnly, onChange }: {
  rules: IacRule[]; defaults: IacRule[]; readOnly: boolean; onChange: (r: IacRule[]) => void;
}) {
  const { t, locale } = useI18n();
  const toast = useToast();
  const preview = useMutation({
    mutationFn: () => api.settings.iacPreview(rules.filter((r) => r.key.trim())),
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const set = (i: number, patch: Partial<IacRule>) => onChange(rules.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const move = (i: number, d: -1 | 1) => {
    const next = [...rules];
    [next[i], next[i + d]] = [next[i + d], next[i]];
    onChange(next);
  };
  const p = preview.data;

  return (
    <Card className="lg:col-span-2">
      <CardHeader title={t("iac.settingsTitle")} subtitle={t("iac.settingsHint")} icon={<Code2 className="h-4 w-4" />}
        actions={
          <div className="flex items-center gap-2">
            <Button size="sm" variant="ghost" icon={<Eye className="h-4 w-4" />} loading={preview.isPending} onClick={() => preview.mutate()}>{t("iac.preview")}</Button>
            {!readOnly && <Button size="sm" variant="ghost" icon={<RotateCcw className="h-4 w-4" />} onClick={() => onChange(defaults)}>{t("iac.reset")}</Button>}
          </div>
        } />
      <div className="space-y-2 p-5">
        {p && (
          <p className="rounded-lg border border-accent/30 bg-accent/5 px-3 py-2 text-xs text-fg-2">
            {t("iac.previewResult", { iac: fmtNumber(p.iac, locale), manual: fmtNumber(p.manual, locale), unknown: fmtNumber(p.unknown, locale) })}
            {p.tools.length > 0 && <span className="ml-2 text-fg-3">({p.tools.map((x) => `${x.tool} ${fmtNumber(x.count, locale)}`).join(" · ")})</span>}
          </p>
        )}
        {rules.length === 0 && <p className="text-xs text-fg-3">{t("iac.noRules")}</p>}
        {rules.length > 0 && (
          <div className="hidden grid-cols-[28px,1.4fr,130px,1fr,130px,1fr,1fr,auto] gap-2 px-1 text-2xs uppercase tracking-wide text-fg-3 lg:grid">
            <span>#</span><span>{t("iac.colKey")}</span><span>{t("iac.colOp")}</span><span>{t("iac.colValue")}</span>
            <span>{t("iac.colResult")}</span><span>{t("iac.colTool")}</span><span>{t("iac.colSource")}</span><span />
          </div>
        )}
        <fieldset disabled={readOnly} className="space-y-2">
          {rules.map((r, i) => (
            <div key={i} className="grid grid-cols-2 items-center gap-2 rounded-xl border border-line bg-panel-2/30 p-2 lg:grid-cols-[28px,1.4fr,130px,1fr,130px,1fr,1fr,auto] lg:border-0 lg:bg-transparent lg:p-0">
              <span className="font-mono text-2xs text-fg-3">{i + 1}</span>
              <Input className="h-8 font-mono text-xs" value={r.key} maxLength={128} placeholder="iac:terraform" aria-label={t("iac.colKey")} onChange={(e) => set(i, { key: e.target.value })} />
              <Select className="h-8 text-xs" value={r.op} aria-label={t("iac.colOp")} onChange={(e) => set(i, { op: e.target.value as IacRule["op"] })}>
                {(["exists", "equals", "matches"] as const).map((o) => <option key={o} value={o}>{t(`iac.op.${o}` as TKey)}</option>)}
              </Select>
              <Input className="h-8 font-mono text-xs" value={r.value} maxLength={256} disabled={r.op === "exists"} placeholder={r.op === "matches" ? "*terraform*" : "true"} aria-label={t("iac.colValue")} onChange={(e) => set(i, { value: e.target.value })} />
              <Select className="h-8 text-xs" value={r.result} aria-label={t("iac.colResult")} onChange={(e) => set(i, { result: e.target.value as IacRule["result"] })}>
                <option value="iac">{t("iac.iac")}</option>
                <option value="manual">{t("iac.manual")}</option>
              </Select>
              <Input className="h-8 text-xs" value={r.tool} maxLength={64} disabled={r.result !== "iac"} placeholder="Terraform" aria-label={t("iac.colTool")} onChange={(e) => set(i, { tool: e.target.value })} />
              <Input className="h-8 font-mono text-xs" value={r.source_key} maxLength={128} placeholder="—" aria-label={t("iac.colSource")} onChange={(e) => set(i, { source_key: e.target.value })} />
              <div className="flex items-center gap-0.5">
                <IconButton disabled={i === 0} onClick={() => move(i, -1)} icon={<ArrowUp className="h-3.5 w-3.5" />} aria-label={t("iac.moveUp")} title={t("iac.moveUp")} />
                <IconButton disabled={i === rules.length - 1} onClick={() => move(i, 1)} icon={<ArrowDown className="h-3.5 w-3.5" />} aria-label={t("iac.moveDown")} title={t("iac.moveDown")} />
                <IconButton onClick={() => onChange(rules.filter((_, j) => j !== i))} icon={<Trash2 className="h-3.5 w-3.5" />} aria-label={t("common.delete")} title={t("common.delete")} />
              </div>
            </div>
          ))}
        </fieldset>
        {!readOnly && (
          <Button size="sm" variant="ghost" icon={<Plus className="h-4 w-4" />} onClick={() => onChange([...rules, { ...EMPTY }])}>{t("iac.addRule")}</Button>
        )}
      </div>
    </Card>
  );
}
