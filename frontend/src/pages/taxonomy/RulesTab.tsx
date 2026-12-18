import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Plus, Scale, Trash2 } from "lucide-react";
import { useState } from "react";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { ChipsInput, Field, Input, Select, Textarea, Toggle } from "../../components/ui/Field";
import { ConfirmButton } from "../../components/ui/Layout";
import { Modal } from "../../components/ui/Modal";
import { EmptyState, LoadingBlock } from "../../components/ui/States";
import { useI18n, type TKey } from "../../i18n";
import { api, type Rule, type RuleInput, type RuleKind, type Taxonomy } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { errMsg, useToast } from "../../lib/toast-context";
import { severityTone } from "../../lib/tones";

type Cfg = { if_key: string; if_in: string[]; then_required: string[]; left: string; right: string; key: string; values: string[]; allowed: string[] };

function toCfg(r?: Rule): Cfg {
  const c = (r?.config ?? {}) as Record<string, unknown>;
  const cond = (c.if ?? {}) as { key?: string; in?: string[] };
  const arr = (v: unknown) => (Array.isArray(v) ? v.map(String) : []);
  return {
    if_key: cond.key ?? "", if_in: arr(cond.in), then_required: arr(c.then_required), left: String(c.left ?? ""),
    right: String(c.right ?? ""), key: String(c.key ?? ""), values: arr(c.values), allowed: arr(c.allowed),
  };
}

function fromCfg(kind: RuleKind, c: Cfg): Record<string, unknown> {
  const cond = c.if_in.length ? { key: c.if_key, in: c.if_in } : { key: c.if_key, exists: true };
  if (kind === "requires") return { if: cond, then_required: c.then_required };
  if (kind === "equals") return { left: c.left, right: c.right };
  if (kind === "forbidden_value") return { key: c.key, values: c.values };
  return { if: cond, key: c.key, allowed: c.allowed };
}

function summary(r: Rule, t: (k: TKey, v?: Record<string, string | number>) => string): string {
  const c = toCfg(r);
  const cond = c.if_in.length ? `${c.if_key} ∈ {${c.if_in.join(", ")}}` : t("rules.exists", { key: c.if_key });
  if (r.kind === "requires") return t("rules.sumRequires", { cond, keys: c.then_required.join(", ") });
  if (r.kind === "equals") return t("rules.sumEquals", { left: c.left, right: c.right });
  if (r.kind === "forbidden_value") return t("rules.sumForbidden", { key: c.key, values: c.values.join(", ") });
  return t("rules.sumConditional", { cond, key: c.key, values: c.allowed.join(", ") });
}

export function RulesTab({ taxonomy }: { taxonomy?: Taxonomy }) {
  const { t } = useI18n();
  const { can } = useAuth();
  const [editing, setEditing] = useState<Rule | "new" | null>(null);
  if (!taxonomy) return <LoadingBlock rows={4} />;
  const keys = taxonomy.dimensions.map((d) => d.key);

  return (
    <div>
      <div className="mb-4 flex items-center justify-between gap-4">
        <p className="max-w-2xl text-sm text-fg-2">{t("rules.intro")}</p>
        {can("taxonomy:write") && <Button size="sm" variant="primary" icon={<Plus className="h-4 w-4" />} onClick={() => setEditing("new")}>{t("rules.new")}</Button>}
      </div>
      {taxonomy.rules.length === 0 ? (
        <Card><EmptyState icon={<Scale />} title={t("rules.empty")} description={t("rules.emptyText")} /></Card>
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {taxonomy.rules.map((r) => (
            <Card key={r.id} className={`cursor-pointer p-4 transition hover:border-accent/40 ${r.is_active ? "" : "opacity-50"}`} onClick={() => can("taxonomy:write") && setEditing(r)}>
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="truncate font-medium">{r.name}</div>
                  <div className="mt-1 text-xs text-fg-3">{r.description}</div>
                </div>
                <div className="flex shrink-0 gap-1.5">
                  <Badge tone="accent">{t(`ruleKind.${r.kind}` as TKey)}</Badge>
                  <Badge tone={severityTone(r.severity)}>{t(`severity.${r.severity}` as TKey)}</Badge>
                </div>
              </div>
              <div className="mt-3 rounded-lg bg-panel-2/60 px-3 py-2 font-mono text-2xs text-fg-2">{summary(r, t)}</div>
              {r.applies_to.length > 0 && <div className="mt-2 font-mono text-2xs text-fg-3">{r.applies_to.join(", ")}</div>}
            </Card>
          ))}
        </div>
      )}
      {editing && <RuleModal rule={editing === "new" ? undefined : editing} keys={keys} onClose={() => setEditing(null)} />}
    </div>
  );
}

function KeySelect({ value, onChange, keys }: { value: string; onChange: (v: string) => void; keys: string[] }) {
  return (
    <Select value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">—</option>
      {keys.map((k) => <option key={k} value={k}>{k}</option>)}
    </Select>
  );
}

function RuleModal({ rule, keys, onClose }: { rule?: Rule; keys: string[]; onClose: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const [name, setName] = useState(rule?.name ?? "");
  const [description, setDescription] = useState(rule?.description ?? "");
  const [kind, setKind] = useState<RuleKind>(rule?.kind ?? "requires");
  const [severity, setSeverity] = useState(rule?.severity ?? "medium");
  const [appliesTo, setAppliesTo] = useState(rule?.applies_to ?? []);
  const [active, setActive] = useState(rule?.is_active ?? true);
  const [cfg, setCfg] = useState<Cfg>(() => toCfg(rule));
  const set = <K extends keyof Cfg>(k: K, v: Cfg[K]) => setCfg((c) => ({ ...c, [k]: v }));

  const save = useMutation({
    mutationFn: () => {
      const body: RuleInput = { name, description, kind, severity, config: fromCfg(kind, cfg), applies_to: appliesTo, is_active: active };
      return rule ? api.taxonomy.updateRule(rule.id, body) : api.taxonomy.createRule(body);
    },
    onSuccess: () => {
      toast.push(t("common.saved"), "ok");
      qc.invalidateQueries({ queryKey: ["taxonomy"] });
      onClose();
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });

  const condition = (
    <div className="grid gap-3 rounded-xl border border-line bg-panel-2/40 p-3 md:grid-cols-2">
      <Field label={t("rules.ifKey")}><KeySelect value={cfg.if_key} onChange={(v) => set("if_key", v)} keys={keys} /></Field>
      <Field label={t("rules.ifIn")} hint={t("rules.ifInHint")}><ChipsInput mono value={cfg.if_in} onChange={(v) => set("if_in", v)} /></Field>
    </div>
  );

  return (
    <Modal
      open
      onClose={onClose}
      size="lg"
      title={rule ? t("rules.edit") : t("rules.new")}
      footer={
        <>
          {rule && (
            <ConfirmButton
              className="mr-auto"
              variant="danger"
              icon={<Trash2 className="h-4 w-4" />}
              title={t("rules.delete")}
              message={t("rules.deleteText", { name: rule.name })}
              onConfirm={async () => {
                await api.taxonomy.deleteRule(rule.id);
                qc.invalidateQueries({ queryKey: ["taxonomy"] });
                onClose();
              }}
            >
              {t("common.delete")}
            </ConfirmButton>
          )}
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" loading={save.isPending} disabled={!name.trim()} onClick={() => save.mutate()}>{t("common.save")}</Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="grid gap-4 md:grid-cols-2">
          <Field label={t("rules.name")}><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label={t("rules.kind")}>
            <Select value={kind} onChange={(e) => setKind(e.target.value as RuleKind)}>
              {(["requires", "equals", "forbidden_value", "conditional_values"] as const).map((k) => <option key={k} value={k}>{t(`ruleKind.${k}` as TKey)}</option>)}
            </Select>
          </Field>
        </div>
        <p className="rounded-lg bg-accent/5 px-3 py-2 text-xs text-fg-2">{t(`rules.help.${kind}` as TKey)}</p>
        {kind === "requires" && (
          <>
            {condition}
            <Field label={t("rules.thenRequired")}><ChipsInput mono value={cfg.then_required} onChange={(v) => set("then_required", v)} placeholder={keys.slice(0, 3).join(", ")} /></Field>
          </>
        )}
        {kind === "equals" && (
          <div className="grid gap-4 md:grid-cols-2">
            <Field label={t("rules.left")}><KeySelect value={cfg.left} onChange={(v) => set("left", v)} keys={keys} /></Field>
            <Field label={t("rules.right")}><KeySelect value={cfg.right} onChange={(v) => set("right", v)} keys={keys} /></Field>
          </div>
        )}
        {kind === "forbidden_value" && (
          <div className="grid gap-4 md:grid-cols-2">
            <Field label={t("rules.key")}><KeySelect value={cfg.key} onChange={(v) => set("key", v)} keys={keys} /></Field>
            <Field label={t("rules.forbidden")}><ChipsInput mono value={cfg.values} onChange={(v) => set("values", v)} placeholder="tbd, unknown, n/a" /></Field>
          </div>
        )}
        {kind === "conditional_values" && (
          <>
            {condition}
            <div className="grid gap-4 md:grid-cols-2">
              <Field label={t("rules.key")}><KeySelect value={cfg.key} onChange={(v) => set("key", v)} keys={keys} /></Field>
              <Field label={t("rules.allowed")}><ChipsInput mono value={cfg.allowed} onChange={(v) => set("allowed", v)} /></Field>
            </div>
          </>
        )}
        <div className="grid gap-4 md:grid-cols-2">
          <Field label={t("taxonomy.severity")}>
            <Select value={severity} onChange={(e) => setSeverity(e.target.value as Rule["severity"])}>
              {(["low", "medium", "high", "critical"] as const).map((s) => <option key={s} value={s}>{t(`severity.${s}` as TKey)}</option>)}
            </Select>
          </Field>
          <Field label={t("taxonomy.appliesTo")} hint={t("taxonomy.appliesToHint")}><ChipsInput mono value={appliesTo} onChange={setAppliesTo} placeholder="s3:*" /></Field>
        </div>
        <Field label={t("taxonomy.description")}><Textarea value={description} onChange={(e) => setDescription(e.target.value)} /></Field>
        <Toggle checked={active} onChange={setActive} label={t("taxonomy.active")} />
      </div>
    </Modal>
  );
}
