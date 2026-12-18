import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, ArrowRight, Search } from "lucide-react";
import { useState } from "react";
import { Badge } from "../../../components/ui/Badge";
import { Button } from "../../../components/ui/Button";
import { Card } from "../../../components/ui/Card";
import { Input, Select } from "../../../components/ui/Field";
import { Pagination } from "../../../components/ui/Layout";
import { EmptyState, ErrorState, LoadingBlock } from "../../../components/ui/States";
import { useI18n } from "../../../i18n";
import { api, type ImportDecision, type ImportField, type ImportItem, type ImportItemStatus, type ValueImport } from "../../../lib/api";
import { cn } from "../../../lib/cn";
import { fmtNumber } from "../../../lib/format";
import { errMsg, useToast } from "../../../lib/toast-context";
import { ITEM_STATUSES, itemStatusTone } from "./importUi";

const PAGE = 100;
const BULK: ImportDecision[] = ["create", "alias", "update", "reactivate", "skip"];

/** Step 3: one line per value with its status against the referential and the reviewer's decision. */
export function ReviewStep({ imp, ro, onBack, onNext }: { imp: ValueImport; ro: boolean; onBack: () => void; onNext: () => void }) {
  const { t, locale } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const [status, setStatus] = useState<ImportItemStatus | "">("");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const query = { status: status || undefined, q: search.trim() || undefined, offset, limit: PAGE };
  const items = useQuery({
    queryKey: ["value-import-items", imp.id, query],
    queryFn: () => api.valueImports.items(imp.id, query),
    placeholderData: keepPreviousData,
  });
  const decide = useMutation({
    mutationFn: (body: Parameters<typeof api.valueImports.decide>[1]) => api.valueImports.decide(imp.id, body),
    onSuccess: (r) => {
      qc.setQueryData<ValueImport>(["value-import", imp.id], (old) => (old ? { ...old, stats: r.stats } : old));
      qc.invalidateQueries({ queryKey: ["value-import-items", imp.id] });
      setSelected(new Set());
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const rows = items.data?.items ?? [];
  const counts = imp.stats.status ?? {};
  const allOnPage = rows.length > 0 && rows.every((r) => selected.has(r.key));
  const toggle = (k: string) => setSelected((s) => { const n = new Set(s); if (n.has(k)) n.delete(k); else n.add(k); return n; });

  return (
    <div className="space-y-4">
      <Card className="space-y-3 p-4">
        <div className="flex flex-wrap items-center gap-2" role="toolbar" aria-label={t("valueImport.filters")}>
          <Chip active={!status} onClick={() => { setStatus(""); setOffset(0); }} label={t("valueImport.all")} n={imp.stats.total ?? 0} />
          {ITEM_STATUSES.filter((s) => counts[s]).map((s) => (
            <Chip key={s} active={status === s} onClick={() => { setStatus(s); setOffset(0); }} label={t(`valueImport.status.${s}`)} n={counts[s] ?? 0} />
          ))}
          <div className="relative ml-auto w-56">
            <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-fg-3" />
            <Input className="pl-8" placeholder={t("common.search")} value={search} onChange={(e) => { setSearch(e.target.value); setOffset(0); }} />
          </div>
        </div>
        {!ro && (
          <div className="flex flex-wrap items-center gap-2 text-xs text-fg-2">
            <span>{selected.size ? t("valueImport.selected", { n: selected.size }) : status ? t("valueImport.bulkStatus", { status: t(`valueImport.status.${status}`) }) : t("valueImport.bulkHint")}</span>
            {(selected.size > 0 || status) && BULK.map((d) => (
              <Button key={d} size="xs" variant={d === "skip" ? "ghost" : "secondary"} loading={decide.isPending && decide.variables?.decision === d}
                onClick={() => decide.mutate(selected.size ? { decision: d, keys: [...selected] } : { decision: d, status: status as ImportItemStatus })}>
                {t(`valueImport.decision.${d}`)}
              </Button>
            ))}
          </div>
        )}
      </Card>

      <Card className="overflow-hidden">
        {items.isError ? <ErrorState error={items.error} onRetry={() => items.refetch()} /> : items.isPending ? <LoadingBlock rows={6} /> : !rows.length ? (
          <EmptyState title={t("valueImport.noItems")} />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-panel-2">
                <tr>
                  {!ro && <th className="w-8 px-3 py-2"><input type="checkbox" aria-label={t("valueImport.selectPage")} checked={allOnPage}
                    onChange={() => setSelected((s) => { const n = new Set(s); rows.forEach((r) => (allOnPage ? n.delete(r.key) : n.add(r.key))); return n; })} /></th>}
                  <th className="label px-3 py-2 text-left">{t("taxonomy.value")}</th>
                  <th className="label px-3 py-2 text-left">{t("valueImport.statusCol")}</th>
                  <th className="label px-3 py-2 text-right">{t("valueImport.usageCol")}</th>
                  <th className="label w-[38%] px-3 py-2 text-left">{t("valueImport.detail")}</th>
                  <th className="label px-3 py-2 text-left">{t("valueImport.decisionCol")}</th>
                  <th className="label px-3 py-2 text-right">{t("valueImport.rows")}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((it) => (
                  <Row key={it.key} it={it} ro={ro} checked={selected.has(it.key)} onCheck={() => toggle(it.key)}
                    onDecide={(decision, update_fields) => decide.mutate({ decision, keys: [it.key], update_fields })} />
                ))}
              </tbody>
            </table>
          </div>
        )}
        <Pagination offset={offset} limit={PAGE} total={items.data?.total ?? 0} onChange={setOffset} />
      </Card>

      <div className="flex justify-between gap-2">
        <Button variant="ghost" icon={<ArrowLeft className="h-4 w-4" />} onClick={onBack}>{t("valueImport.stepStructure")}</Button>
        <Button variant="primary" icon={<ArrowRight className="h-4 w-4" />} onClick={onNext}>
          {t("valueImport.toValidate", { n: fmtNumber((imp.stats.decision?.create ?? 0) + (imp.stats.decision?.alias ?? 0) + (imp.stats.decision?.update ?? 0) + (imp.stats.decision?.reactivate ?? 0), locale) })}
        </Button>
      </div>
    </div>
  );
}

function Chip({ active, onClick, label, n }: { active: boolean; onClick: () => void; label: string; n: number }) {
  return (
    <button type="button" aria-pressed={active} onClick={onClick}
      className={cn("inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs transition", active ? "border-accent bg-accent/10 text-fg" : "border-line text-fg-2 hover:border-accent/40")}>
      {label} <span className="font-mono text-fg-3">{n}</span>
    </button>
  );
}

function Row({ it, ro, checked, onCheck, onDecide }: {
  it: ImportItem; ro: boolean; checked: boolean; onCheck: () => void; onDecide: (d: ImportDecision, fields?: ImportField[]) => void;
}) {
  const { t, locale } = useI18n();
  const fields = Object.keys(it.fields) as ImportField[];
  return (
    <tr className={cn("border-t border-line align-top", it.decision === "skip" && "text-fg-3")}>
      {!ro && <td className="px-3 py-2"><input type="checkbox" aria-label={it.value} checked={checked} onChange={onCheck} /></td>}
      <td className="px-3 py-2">
        <div className="font-mono text-fg">{it.value}</div>
        {it.label && <div className="text-xs text-fg-3">{it.label}</div>}
      </td>
      <td className="px-3 py-2"><Badge tone={itemStatusTone(it.status)}>{t(`valueImport.status.${it.status}`)}</Badge></td>
      <td className="px-3 py-2 text-right font-mono text-xs" title={t("valueImport.usageHint")}>{it.usage ? fmtNumber(it.usage, locale) : <span className="text-fg-3">0</span>}</td>
      <td className="space-y-1 px-3 py-2 text-xs">
        {it.target && it.target !== it.value && <div>{t("valueImport.matches")} <span className="font-mono text-fg">{it.target}</span></div>}
        {it.reason && <div className="text-bad">{t(`valueImport.reason.${it.reason as "too_long"}`)}</div>}
        {fields.map((f) => (
          <div key={f}>
            <span className="text-fg-3">{t(`valueImport.role.${f}`)} : </span>
            {f === "aliases" ? <span className="text-accent">+ {it.aliases.join(", ")}</span> : (
              <><span className="text-fg-3 line-through">{(it.existing?.[f] as string) || "∅"}</span> → <span className="text-accent">{it[f]}</span></>
            )}
            {it.decision === "update" && !ro && (
              <label className="ml-2 inline-flex items-center gap-1">
                <input type="checkbox" checked={it.update_fields.includes(f)}
                  onChange={(e) => onDecide("update", e.target.checked ? [...it.update_fields, f] : it.update_fields.filter((x) => x !== f))} />
              </label>
            )}
          </div>
        ))}
        {it.warnings.map((w) => <div key={w} className="flex items-center gap-1 text-warn"><AlertTriangle className="h-3 w-3" /> {t(`valueImport.warning.${w as "unknown_parent"}`)}</div>)}
      </td>
      <td className="px-3 py-2">
        {ro || it.choices.length < 2 ? <span className="text-xs">{t(`valueImport.decision.${it.decision}`)}</span> : (
          <Select aria-label={t("valueImport.decisionCol")} className="h-8 min-w-[11rem] text-xs" value={it.decision} onChange={(e) => onDecide(e.target.value as ImportDecision)}>
            {it.choices.map((c) => <option key={c} value={c}>{t(`valueImport.decision.${c}`)}</option>)}
          </Select>
        )}
      </td>
      <td className="px-3 py-2 text-right font-mono text-2xs text-fg-3">{it.rows.slice(0, 4).join(", ")}{it.rows.length > 4 ? "…" : ""}</td>
    </tr>
  );
}
