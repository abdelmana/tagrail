import { useState } from "react";
import { Button } from "../../../components/ui/Button";
import { ChipsInput, Field, Input, Select, Textarea, Toggle } from "../../../components/ui/Field";
import { Drawer } from "../../../components/ui/Modal";
import { useI18n } from "../../../i18n";
import type { Dimension, DimensionInput } from "../../../lib/api";
import { useAuth } from "../../../lib/auth-context";
import { toInput } from "./formatPresets";
import { useSaveDimension } from "./useDimension";

export function AdvancedDrawer({ dim, dims, onClose }: { dim: Dimension; dims: Dimension[]; onClose: () => void }) {
  const { t } = useI18n();
  const { can } = useAuth();
  const ro = !can("taxonomy:write");
  const save = useSaveDimension(dim);
  const [initial] = useState<DimensionInput>(() => toInput(dim));
  const [f, setF] = useState<DimensionInput>(initial);
  const set = <K extends keyof DimensionInput>(k: K, v: DimensionInput[K]) => setF((x) => ({ ...x, [k]: v }));
  const others = dims.filter((d) => d.id !== dim.id);
  const changed = (): Partial<DimensionInput> => Object.fromEntries(
    Object.entries(f).filter(([k, v]) => JSON.stringify(v) !== JSON.stringify(initial[k as keyof DimensionInput])),
  );

  return (
    <Drawer
      open
      onClose={onClose}
      title={t("dimensions.advanced")}
      subtitle={<span className="font-mono">{dim.key}</span>}
      actions={!ro && <Button size="sm" variant="primary" loading={save.isPending} onClick={() => save.mutate(changed(), { onSuccess: onClose })}>{t("common.save")}</Button>}
    >
      <fieldset disabled={ro} className="space-y-5">
        <Field label={t("taxonomy.key")} hint={t("taxonomy.keyHint")}><Input className="font-mono" value={f.key} maxLength={128} onChange={(e) => set("key", e.target.value)} /></Field>
        <Field label={t("dimensions.keyAliases")} hint={t("dimensions.keyAliasesHint")}><ChipsInput mono value={f.aliases} onChange={(v) => set("aliases", v)} placeholder="Env, STAGE" /></Field>
        <Field label={t("taxonomy.appliesTo")} hint={t("taxonomy.appliesToHint")}><ChipsInput mono value={f.applies_to} onChange={(v) => set("applies_to", v)} placeholder="ec2:*, s3:bucket" /></Field>
        <div className="grid gap-4 md:grid-cols-2">
          <Field label={t("taxonomy.parentKey")} hint={t("taxonomy.parentKeyHint")}>
            <Select value={f.parent_key ?? ""} onChange={(e) => set("parent_key", e.target.value || null)}>
              <option value="">—</option>
              {others.map((d) => <option key={d.id} value={d.key}>{d.key}</option>)}
            </Select>
          </Field>
          <Field label={t("taxonomy.deriveFrom")} hint={t("taxonomy.deriveFromHint")}>
            <Select value={f.derive_from ?? ""} onChange={(e) => set("derive_from", e.target.value || null)}>
              <option value="">—</option>
              {others.map((d) => <option key={d.id} value={d.key}>{d.key}</option>)}
            </Select>
          </Field>
          <Field label={t("taxonomy.defaultValue")} hint={t("taxonomy.defaultValueHint")}><Input value={f.default_value ?? ""} onChange={(e) => set("default_value", e.target.value)} /></Field>
          <Field label={t("taxonomy.sortOrder")}><Input type="number" value={f.sort_order} onChange={(e) => set("sort_order", Number(e.target.value) || 0)} /></Field>
        </div>
        <Field label={t("taxonomy.aiHint")} hint={t("taxonomy.aiHintHint")}><Textarea value={f.ai_hint} onChange={(e) => set("ai_hint", e.target.value)} maxLength={2000} /></Field>
        <Toggle disabled={ro} checked={f.sensitive} onChange={(v) => set("sensitive", v)} label={t("ai.ref.sensitive")} hint={t("ai.ref.sensitiveHint")} />
      </fieldset>
    </Drawer>
  );
}
