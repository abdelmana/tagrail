import { useMutation, useQuery } from "@tanstack/react-query";
import { ClipboardPaste, Plus, Search } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Badge } from "../../../components/ui/Badge";
import { Button } from "../../../components/ui/Button";
import { Card, CardHeader } from "../../../components/ui/Card";
import { Input, Segmented, Textarea } from "../../../components/ui/Field";
import { InlineEdit } from "../../../components/ui/InlineEdit";
import { ConfirmButton, Pagination } from "../../../components/ui/Layout";
import { Modal } from "../../../components/ui/Modal";
import { EmptyState, ErrorState, LoadingBlock } from "../../../components/ui/States";
import { useI18n } from "../../../i18n";
import { api, type AllowedValue, type Dimension } from "../../../lib/api";
import { useAuth } from "../../../lib/auth-context";
import { cn } from "../../../lib/cn";
import { fmtNumber } from "../../../lib/format";
import { errMsg, useToast } from "../../../lib/toast-context";
import { useInvalidateReferential } from "./useDimension";
import { ValueDrafts } from "./ValueDrafts";

const PAGE = 100;
type Filter = "active" | "inactive" | "undescribed";

export function ValuesTable({ dim, usage }: { dim: Dimension; usage: Map<string, number> }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const invalidate = useInvalidateReferential();
  const ro = !can("taxonomy:write");
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<Filter>("active");
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [pasteOpen, setPasteOpen] = useState(false);
  const [draft, setDraft] = useState({ value: "", description: "" });

  const q = useQuery({
    queryKey: ["values", dim.id, search, filter === "active" ? "a" : "all", offset],
    queryFn: () => api.taxonomy.values(dim.id, { search, offset, limit: PAGE, include_inactive: filter !== "active" }),
    placeholderData: (p) => p,
  });
  const rows = (q.data?.items ?? []).filter((v) =>
    filter === "inactive" ? !v.is_active : filter === "undescribed" ? !v.description.trim() && v.is_active : true);

  const update = async (v: AllowedValue, patch: Partial<AllowedValue>) => {
    try {
      await api.taxonomy.updateValue(v.id, patch);
      invalidate(dim.id);
    } catch (e) {
      toast.push(errMsg(e), "bad");
      throw e;
    }
  };
  const add = useMutation({
    mutationFn: () => api.taxonomy.upsertValues(dim.id, [{ value: draft.value.trim(), description: draft.description.trim() }]),
    onSuccess: () => {
      setDraft({ value: "", description: "" });
      invalidate(dim.id);
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const bulk = async (action: "activate" | "deactivate" | "delete") => {
    try {
      const r = await api.taxonomy.valuesAction(dim.id, [...selected], action);
      toast.push(t("dimensions.bulkDone", { n: r.updated }), "ok");
      setSelected(new Set());
      invalidate(dim.id);
    } catch (e) {
      toast.push(errMsg(e), "bad");
    }
  };
  const submitAdd = (e: FormEvent) => {
    e.preventDefault();
    if (draft.value.trim() && draft.description.trim()) add.mutate();
  };
  const toggle = (id: string) => setSelected((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  return (
    <Card id="dim-values" className="scroll-mt-24 overflow-hidden">
      <CardHeader
        title={t("dimensions.valuesTitle", { n: dim.value_count })}
        subtitle={dim.value_type === "enum" ? t("dimensions.valuesHintClosed") : t("dimensions.valuesHintCatalog")}
        actions={!ro && <Button size="sm" variant="secondary" icon={<ClipboardPaste className="h-4 w-4" />} onClick={() => setPasteOpen(true)}>{t("dimensions.paste")}</Button>}
      />
      <div className="space-y-3 p-5">
        {!ro && <ValueDrafts dim={dim} />}
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative w-full max-w-xs">
            <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-fg-3" />
            <Input className="pl-8" placeholder={t("common.search")} value={search} onChange={(e) => { setSearch(e.target.value); setOffset(0); }} />
          </div>
          <Segmented<Filter> size="sm" value={filter} onChange={(v) => { setFilter(v); setOffset(0); }}
            options={[{ value: "active", label: t("dimensions.vfActive") }, { value: "undescribed", label: t("dimensions.vfUndescribed") }, { value: "inactive", label: t("dimensions.vfInactive") }]} />
          {selected.size > 0 && !ro && (
            <div className="ml-auto flex items-center gap-2 rounded-lg border border-accent/50 bg-accent/10 px-3 py-1 text-xs">
              <span className="text-fg">{t("inventory.selected", { n: selected.size })}</span>
              <Button size="xs" variant="secondary" onClick={() => void bulk("activate")}>{t("common.enable")}</Button>
              <Button size="xs" variant="secondary" onClick={() => void bulk("deactivate")}>{t("common.disable")}</Button>
              <ConfirmButton size="xs" variant="danger" title={t("common.delete")} message={t("dimensions.bulkDeleteText", { n: selected.size })} onConfirm={() => bulk("delete")}>{t("common.delete")}</ConfirmButton>
            </div>
          )}
        </div>

        {!ro && (
          <form onSubmit={submitAdd} className="grid gap-2 rounded-xl border border-dashed border-line-strong p-3 md:grid-cols-[1fr,3fr,auto]">
            <Input className="font-mono" placeholder={t("taxonomy.value")} value={draft.value} maxLength={256} onChange={(e) => setDraft({ ...draft, value: e.target.value })} aria-label={t("taxonomy.value")} />
            <Input placeholder={t("dimensions.descriptionRequired")} value={draft.description} maxLength={1000} onChange={(e) => setDraft({ ...draft, description: e.target.value })} aria-label={t("taxonomy.description")} />
            <Button type="submit" variant="primary" icon={<Plus className="h-4 w-4" />} loading={add.isPending} disabled={!draft.value.trim() || !draft.description.trim()}>{t("dimensions.addValue")}</Button>
          </form>
        )}

        {q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : q.isPending ? <LoadingBlock rows={4} /> : rows.length === 0 ? (
          <EmptyState className="py-8" title={t("dimensions.valuesEmpty")} description={t("dimensions.valuesEmptyText")} />
        ) : (
          <div className="overflow-x-auto rounded-xl border border-line-strong">
            <table className="w-full text-sm">
              <thead className="bg-panel-2">
                <tr>
                  {!ro && <th className="w-10 px-3"><input type="checkbox" aria-label="select all" checked={rows.every((r) => selected.has(r.id))}
                    onChange={(e) => setSelected(e.target.checked ? new Set(rows.map((r) => r.id)) : new Set())} className="accent-[rgb(var(--accent))]" /></th>}
                  <th className="label px-3 py-2 text-left">{t("taxonomy.value")}</th>
                  <th className="label w-[40%] px-3 py-2 text-left">{t("taxonomy.description")}</th>
                  {dim.parent_key && <th className="label px-3 py-2 text-left">{dim.parent_key}</th>}
                  <th className="label px-3 py-2 text-left">{t("taxonomy.aliases")}</th>
                  <th className="label px-3 py-2 text-right">{t("dimensions.usage")}</th>
                  <th className="label px-3 py-2 text-left">{t("discovery.status")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {rows.map((v) => (
                  <tr key={v.id} className={cn(selected.has(v.id) && "bg-accent/5")}>
                    {!ro && <td className="px-3"><input type="checkbox" aria-label="select" checked={selected.has(v.id)} onChange={() => toggle(v.id)} className="accent-[rgb(var(--accent))]" /></td>}
                    <td className={cn("px-3 py-2 font-mono text-sm font-semibold", !v.is_active && "line-through")}>
                      <InlineEdit disabled={ro} value={v.value} onSave={(x) => update(v, { value: x })} ariaLabel={t("taxonomy.value")} />
                    </td>
                    <td className={cn("px-3 py-2", v.description.trim() ? "text-fg" : "text-warn")}>
                      <InlineEdit disabled={ro} multiline value={v.description} placeholder={t("dimensions.addDescription")} onSave={(x) => update(v, { description: x })} ariaLabel={t("taxonomy.description")} />
                    </td>
                    {dim.parent_key && <td className="px-3 py-2 font-mono"><InlineEdit disabled={ro} value={v.parent ?? ""} placeholder="—" onSave={(x) => update(v, { parent: x })} /></td>}
                    <td className="max-w-[220px] px-3 py-2 font-mono text-xs">
                      <InlineEdit disabled={ro} value={v.aliases.join(", ")} placeholder="—"
                        onSave={(x) => update(v, { aliases: x.split(",").map((s) => s.trim()).filter(Boolean) })} ariaLabel={t("taxonomy.aliases")} />
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-xs text-fg-2">{usage.has(v.value) ? fmtNumber(usage.get(v.value), locale) : "0"}</td>
                    <td className="px-3 py-2">
                      {v.is_active ? <Badge tone="ok">{t("dimensions.active")}</Badge> : <Badge>{t("dimensions.inactive")}</Badge>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <Pagination offset={offset} limit={PAGE} total={q.data?.total ?? 0} onChange={setOffset} />
          </div>
        )}
      </div>
      <PasteModal open={pasteOpen} onClose={() => setPasteOpen(false)} dim={dim} onDone={() => invalidate(dim.id)} />
    </Card>
  );
}

function PasteModal({ open, onClose, dim, onDone }: { open: boolean; onClose: () => void; dim: Dimension; onDone: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const [text, setText] = useState("");
  const items = text.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
    const [value, description, parent] = l.split(/[;\t]/).map((s) => s?.trim());
    return { value, description: description ?? "", ...(parent ? { parent } : {}) };
  }).filter((i) => i.value);
  const undescribed = items.filter((i) => !i.description).length;
  const save = useMutation({
    mutationFn: () => api.taxonomy.upsertValues(dim.id, items, "merge"),
    onSuccess: (r) => {
      toast.push(t("taxonomy.valuesImported", { created: r.created, updated: r.updated, deactivated: r.deactivated }), "ok");
      setText("");
      onClose();
      onDone();
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  return (
    <Modal
      open={open}
      onClose={onClose}
      size="lg"
      title={t("dimensions.paste")}
      subtitle={t("dimensions.pasteHint", { parent: dim.parent_key ?? "parent" })}
      footer={
        <>
          <span className="mr-auto text-xs text-fg-2">
            {t("taxonomy.bulkCount", { n: items.length })}
            {undescribed > 0 && <span className="ml-2 text-bad">{t("dimensions.missingDescriptions", { n: undescribed })}</span>}
          </span>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" loading={save.isPending} disabled={!items.length || undescribed > 0} onClick={() => save.mutate()}>{t("common.import")}</Button>
        </>
      }
    >
      <Textarea className="min-h-[240px] font-mono text-xs" value={text} onChange={(e) => setText(e.target.value)}
        placeholder={"crm;CRM — gestion de la relation client\nbilling;Facturation des clients particuliers"} />
    </Modal>
  );
}
