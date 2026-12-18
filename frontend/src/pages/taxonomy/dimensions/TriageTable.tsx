import { EyeOff, Search } from "lucide-react";
import { useState } from "react";
import { Badge } from "../../../components/ui/Badge";
import { Input, Select } from "../../../components/ui/Field";
import { Pagination } from "../../../components/ui/Layout";
import { useI18n } from "../../../i18n";
import { cn } from "../../../lib/cn";
import { fmtNumber } from "../../../lib/format";
import { ADD, IGNORE, SKIP, type Triage } from "./triageState";

const PAGE = 100;

/** Discovered values: value · resources · description (mandatory to add) · action. */
export function TriageTable({ triage, ro, closedList, className }: { triage: Triage; ro?: boolean; closedList: boolean; className?: string }) {
  const { t, locale } = useI18n();
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const q = search.trim().toLowerCase();
  const groups = q ? triage.groups.filter((g) => [g.canonical, ...g.variants].some((i) => i.value.toLowerCase().includes(q))) : triage.groups;
  const visible = groups.slice(offset, offset + PAGE);
  const newTargets = triage.adds;

  return (
    <div className={cn("space-y-2", className)}>
      {triage.groups.length > 8 && (
        <div className="relative max-w-xs">
          <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-fg-3" />
          <Input className="pl-8" placeholder={t("common.search")} value={search} onChange={(e) => { setSearch(e.target.value); setOffset(0); }} />
        </div>
      )}
      <div className="overflow-x-auto rounded-xl border border-line-strong">
        <table className="w-full text-sm">
          <thead className="bg-panel-2">
            <tr>
              <th className="label px-3 py-2 text-left">{t("taxonomy.value")}</th>
              <th className="label px-3 py-2 text-right">{t("command.resources")}</th>
              <th className="label w-[45%] px-3 py-2 text-left">{t("taxonomy.description")}</th>
              <th className="label px-3 py-2 text-left">{t("taxonomy.observedAction")}</th>
            </tr>
          </thead>
          <tbody>
            {visible.map((g) =>
              [g.canonical, ...g.variants].map((i, idx) => {
                const action = triage.actionOf(i.value);
                const isAlias = action !== ADD && action !== IGNORE && action !== SKIP;
                const missing = action === ADD && !triage.descriptions[i.value]?.trim();
                return (
                  <tr key={i.value} className={cn(idx === 0 ? "border-t border-line" : "bg-panel-2/60", action === ADD && !missing && "bg-ok/5")}>
                    <td className={cn("px-3 py-2 font-mono font-semibold", idx > 0 && "pl-8 font-normal text-fg-2")}>
                      {idx > 0 && <span className="mr-1 text-fg-3">↳</span>}{i.value}
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-xs text-fg-2">{fmtNumber(i.count, locale)}</td>
                    <td className="px-3 py-2">
                      {isAlias ? (
                        <Badge tone="info">{t("taxonomy.observedAliasOf", { value: action })}</Badge>
                      ) : action === IGNORE ? (
                        <Badge><EyeOff className="h-3 w-3" /> {t("dimensions.ignoredBadge")}</Badge>
                      ) : (
                        <Input
                          className={cn("h-8 text-xs", missing && "border-bad ring-1 ring-bad/40")}
                          disabled={ro}
                          aria-label={t("taxonomy.description")}
                          placeholder={missing ? t("dimensions.descriptionRequired") : t("dimensions.describeToAdd")}
                          value={triage.descriptions[i.value] ?? ""}
                          maxLength={1000}
                          onChange={(e) => triage.setDescription(i.value, e.target.value)}
                        />
                      )}
                    </td>
                    <td className="px-3 py-2">
                      <Select className="h-8 min-w-[200px] text-xs" disabled={ro} value={action} onChange={(e) => triage.setAction(i.value, e.target.value)}>
                        <option value={SKIP}>{t("dimensions.toSort")}</option>
                        <option value={ADD}>{t("dimensions.addToReferential")}</option>
                        <option value={IGNORE}>{closedList ? t("dimensions.ignore") : t("dimensions.ignorePlain")}</option>
                        {newTargets.filter((a) => a !== i.value).length > 0 && (
                          <optgroup label={t("taxonomy.observedNewGroup")}>
                            {newTargets.filter((a) => a !== i.value).map((a) => <option key={`n-${a}`} value={a}>{t("taxonomy.observedAliasOf", { value: a })}</option>)}
                          </optgroup>
                        )}
                        {triage.existing.length > 0 && (
                          <optgroup label={t("taxonomy.observedExistingGroup")}>
                            {triage.existing.map((v) => <option key={`e-${v}`} value={v}>{t("taxonomy.observedAliasOf", { value: v })}</option>)}
                          </optgroup>
                        )}
                      </Select>
                    </td>
                  </tr>
                );
              }),
            )}
          </tbody>
        </table>
        {groups.length > PAGE && <Pagination offset={offset} limit={PAGE} total={groups.length} onChange={setOffset} />}
      </div>
    </div>
  );
}
