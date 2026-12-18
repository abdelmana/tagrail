import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ArrowRight, Layers3, X } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useI18n, type TKey } from "../../i18n";
import { api, type BreakdownBy, type ReportScope } from "../../lib/api";
import { fmtDate, fmtNumber } from "../../lib/format";
import { Card } from "../ui/Card";
import { Segmented } from "../ui/Field";
import { Busy, EmptyState, Skeleton } from "../ui/States";
import { BreakdownChart } from "./Charts";

export interface Drill { date?: string; violatedKey?: string }

/** Drill-down under a chart: split a day (or a violated tag) by resource type, tag, account or IaC. */
export function DrillPanel({ drill, scope, onClose }: { drill: Drill; scope: ReportScope; onClose: () => void }) {
  const { t, locale } = useI18n();
  const navigate = useNavigate();
  const options: BreakdownBy[] = drill.date ? ["type", "tag", "account"] : drill.violatedKey ? ["type", "account", "iac"] : ["type", "tag", "account", "iac"];
  const [by, setBy] = useState<BreakdownBy>(options[0]);
  const q = useQuery({
    queryKey: ["breakdown", by, drill.date, drill.violatedKey, scope.account_id, scope.resource_type],
    queryFn: () => api.reports.breakdown(by, { ...scope, date: drill.date, violated_key: drill.violatedKey }),
    placeholderData: keepPreviousData,
  });
  const d = q.data;
  // Every resource of a failing-tag drill is non-compliant: show counts, not a 0 % rate.
  const countMode = by === "tag" || !!drill.violatedKey;
  const items = useMemo(() => (d?.items ?? []).map((it) => ({
    ...it, count: it.count ?? it.non_compliant ?? it.total,
    label: by === "iac" ? t(`iac.${it.key}` as TKey) : it.label,
  })), [d, by, t]);

  const open = (key: string) => {
    const f: Record<string, string> = Object.fromEntries(Object.entries({ ...scope }).filter((e): e is [string, string] => !!e[1]));
    if (drill.violatedKey) f.violated_key = drill.violatedKey;
    if (by === "type") f.resource_type = key;
    else if (by === "tag") f.violated_key = key;
    else if (by === "account") f.account_id = key;
    else if (by === "service") f.service = key;
    else if (by === "iac") f.managed_by = key;
    if (!drill.violatedKey && by !== "tag") f.compliant = "false";
    navigate(`/app/inventory?${new URLSearchParams(f)}`);
  };

  const title = drill.date
    ? t("charts.drillDate", { date: fmtDate(drill.date, locale, false) })
    : t("charts.drillTag", { key: drill.violatedKey ?? "" });

  return (
    <Card className="animate-fade-up overflow-hidden">
      <div className="flex flex-wrap items-center gap-3 border-b border-line px-5 py-3">
        <Layers3 className="h-4 w-4 text-accent" />
        <div className="min-w-0 flex-1">
          <div className="text-sm font-semibold">{title}</div>
          <div className="text-2xs text-fg-3">{drill.date ? t("charts.drillDateHint") : t("charts.drillLiveHint")}</div>
        </div>
        <Segmented size="sm" value={by} onChange={setBy} options={options.map((o) => ({ value: o, label: t(`charts.by.${o}` as TKey) }))} />
        <button type="button" onClick={onClose} className="rounded-lg p-1.5 text-fg-3 hover:bg-panel-2 hover:text-fg" aria-label={t("common.close")}>
          <X className="h-4 w-4" />
        </button>
      </div>
      <div className="p-4">
        {!d ? <Skeleton className="h-48" /> : !d.available || d.items.length === 0 ? (
          <EmptyState className="py-8" title={t("charts.noData")} description={drill.date && by !== "tag" ? t("charts.noSnapshot") : undefined} />
        ) : (
          <Busy busy={q.isPlaceholderData}>
            <BreakdownChart items={items} mode={countMode ? "count" : "rate"} onPick={open} />
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-2xs text-fg-3">
              <span>{t("charts.total", { n: fmtNumber(d.total, locale) })}{d.scoped === false ? ` · ${t("charts.globalSnapshot")}` : ""}</span>
              <span className="inline-flex items-center gap-1">{t("charts.clickToOpen")} <ArrowRight className="h-3 w-3" /></span>
            </div>
          </Busy>
        )}
      </div>
    </Card>
  );
}
