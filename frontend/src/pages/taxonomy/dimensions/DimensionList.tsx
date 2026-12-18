import { Compass, Plus, Search } from "lucide-react";
import { useState } from "react";
import { Badge } from "../../../components/ui/Badge";
import { Button } from "../../../components/ui/Button";
import { Card } from "../../../components/ui/Card";
import { Input, Segmented } from "../../../components/ui/Field";
import { EmptyState } from "../../../components/ui/States";
import { useI18n, type TKey } from "../../../i18n";
import type { Completeness, Dimension } from "../../../lib/api";
import { useAuth } from "../../../lib/auth-context";
import { cn } from "../../../lib/cn";
import { severityTone } from "../../../lib/tones";

type Filter = "all" | "incomplete" | "gaps";

export function ScoreDots({ score, max = 4 }: { score: number; max?: number }) {
  return (
    <span className="inline-flex items-center gap-1" aria-label={`${score}/${max}`}>
      {Array.from({ length: max }, (_, i) => (
        <span key={i} className={cn("h-1.5 w-3 rounded-full", i < score ? (score === max ? "bg-ok" : "bg-accent") : "bg-line-strong/60")} />
      ))}
    </span>
  );
}

export function DimensionList({
  dims,
  completeness,
  selected,
  onSelect,
  onCreate,
  undiscovered,
  onDiscover,
}: {
  dims: Dimension[];
  completeness: Map<string, Completeness>;
  selected: string | null;
  onSelect: (id: string) => void;
  onCreate: () => void;
  undiscovered: number;
  onDiscover: () => void;
}) {
  const { t } = useI18n();
  const { can } = useAuth();
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const shown = dims.filter((d) => {
    if (q && !`${d.key} ${d.label}`.toLowerCase().includes(q.toLowerCase())) return false;
    const c = completeness.get(d.id);
    if (filter === "incomplete") return !c || c.score < 4;
    if (filter === "gaps") return !!c && c.unknown_distinct > 0;
    return true;
  });

  return (
    <Card className="h-fit overflow-hidden">
      <div className="space-y-2 border-b border-line p-3">
        <div className="flex items-center gap-2">
          <div className="relative flex-1">
            <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-fg-3" />
            <Input className="pl-8" placeholder={t("common.search")} value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
          {can("taxonomy:write") && <Button size="sm" variant="primary" icon={<Plus className="h-4 w-4" />} onClick={onCreate} aria-label={t("taxonomy.newDimension")} />}
        </div>
        <Segmented<Filter>
          size="sm"
          value={filter}
          onChange={setFilter}
          options={[
            { value: "all", label: t("dimensions.filterAll") },
            { value: "incomplete", label: t("dimensions.filterIncomplete") },
            { value: "gaps", label: t("dimensions.filterGaps") },
          ]}
        />
      </div>
      {dims.length === 0 ? (
        <EmptyState className="py-10" title={t("taxonomy.noDimensions")} description={t("taxonomy.noDimensionsText")} />
      ) : (
        <ul className="max-h-[65vh] divide-y divide-line overflow-y-auto" role="listbox">
          {shown.map((d) => {
            const c = completeness.get(d.id);
            return (
              <li key={d.id}>
                <button
                  type="button"
                  role="option"
                  aria-selected={selected === d.id}
                  onClick={() => onSelect(d.id)}
                  className={cn(
                    "relative flex w-full items-start gap-3 px-4 py-3 text-left transition",
                    selected === d.id ? "bg-accent/10" : "hover:bg-panel-2",
                    !d.is_active && "opacity-60",
                  )}
                >
                  {selected === d.id && <span className="absolute inset-y-2 left-0 w-0.5 rounded-full bg-accent" />}
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className={cn("truncate font-mono text-sm font-semibold", !d.is_active && "line-through")}>{d.key}</span>
                      {d.required && <span className="text-xs text-bad" title={t("taxonomy.required")}>*</span>}
                    </div>
                    <div className="truncate text-xs text-fg-2">{d.label || t(`valueType.${d.value_type}` as TKey)}</div>
                    <div className="mt-1.5 flex items-center gap-2">
                      <ScoreDots score={c?.score ?? 0} />
                      {!d.is_active && <Badge>{t("dimensions.inactive")}</Badge>}
                      {d.is_active && d.enforcement && d.enforcement !== "strict" && (
                        <Badge tone="violet">{t(`enforcement.${d.enforcement}` as TKey)}</Badge>
                      )}
                      {c && c.unknown_distinct > 0 && <Badge tone="warn">{t("dimensions.unref", { n: c.unknown_distinct })}</Badge>}
                    </div>
                  </div>
                  <Badge tone={severityTone(d.severity)}>{t(`severity.${d.severity}` as TKey)}</Badge>
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {undiscovered > 0 && can("taxonomy:write") && (
        <button type="button" onClick={onDiscover} className="flex w-full items-center gap-2 border-t border-line px-4 py-3 text-left text-xs text-accent hover:bg-accent/5">
          <Compass className="h-4 w-4" /> {t("dimensions.undiscovered", { n: undiscovered })}
        </button>
      )}
    </Card>
  );
}
