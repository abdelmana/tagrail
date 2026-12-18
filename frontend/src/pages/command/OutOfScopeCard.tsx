import { useQuery } from "@tanstack/react-query";
import { Bot, EyeOff, Filter, Pencil, ShieldOff, User } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Badge } from "../../components/ui/Badge";
import { Card, CardHeader } from "../../components/ui/Card";
import { LoadingBlock } from "../../components/ui/States";
import { useI18n, type TKey } from "../../i18n";
import { api } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { fmtNumber, fmtRelative } from "../../lib/format";

const SHOWN = 10;

/** What does not count in the compliance rate: types excluded by configuration (and why), exempted resources (and why). */
export function OutOfScopeCard({ accountId }: { accountId: string }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const q = useQuery({ queryKey: ["out-of-scope", accountId], queryFn: () => api.reports.outOfScope(accountId || undefined) });
  const d = q.data;
  const edit = can("settings:write");
  const [all, setAll] = useState(false);
  return (
    <Card className="mt-4">
      <CardHeader title={t("scope.title")} subtitle={t("scope.subtitle")} icon={<EyeOff className="h-4 w-4" />} />
      {!d ? <div className="p-5"><LoadingBlock rows={4} /></div> : (
        <div className="grid gap-6 p-5 lg:grid-cols-2">
          <section aria-labelledby="oos-excluded">
            <div className="mb-3 flex items-baseline justify-between gap-2">
              <h4 id="oos-excluded" className="flex items-center gap-1.5 text-sm font-semibold"><Filter className="h-4 w-4 text-fg-3" />{t("scope.excluded")}</h4>
              <Link to="/app/settings?tab=platform" className="text-xs text-accent hover:underline">{t("common.manage")}</Link>
            </div>
            <p className="mb-3 text-2xs text-fg-3">
              {d.excluded.measured_accounts
                ? t("scope.measured", { n: fmtNumber(d.excluded.total, locale), when: d.excluded.as_of ? fmtRelative(d.excluded.as_of, locale) : "—" })
                : t("scope.notMeasured")}
            </p>
            <ul className="divide-y divide-line rounded-xl border border-line">
              {(all ? d.excluded.items : d.excluded.items.slice(0, SHOWN)).map((r) => (
                <li key={r.pattern} className="px-3 py-2">
                  <div className="flex items-start justify-between gap-2">
                    <span className="min-w-0">
                      <span className="break-all font-mono text-xs font-medium text-fg">
                        {r.kind !== "type" && r.kind !== "arn" ? t(`scope.kind.${r.kind}` as TKey) : r.pattern}
                      </span>
                      {r.kind === "arn" && <Badge className="ml-1.5">{t("scope.kind.arn")}</Badge>}
                    </span>
                    <span className="shrink-0 font-mono text-xs font-semibold" title={t("scope.skipped")}>
                      {d.excluded.measured_accounts ? fmtNumber(r.count, locale) : "—"}
                    </span>
                  </div>
                  {r.types.length > 0 && (r.distinct_types > 1 || r.types[0].type !== r.pattern) && (
                    <div className="mt-1.5 flex flex-wrap gap-1">
                      {r.types.map((x) => <span key={x.type} className="rounded border border-line px-1.5 py-0.5 font-mono text-2xs text-fg-2">{x.type} <span className="text-fg-3">{x.count}</span></span>)}
                      {r.distinct_types > r.types.length && <span className="text-2xs text-fg-3">+{r.distinct_types - r.types.length}</span>}
                    </div>
                  )}
                  <p className="mt-0.5 text-2xs">
                    {r.kind !== "type" && r.kind !== "arn" ? <span className="text-fg-2">{t(`scope.why.${r.kind}` as TKey)}</span>
                      : r.reason ? <span className="text-fg-2">{r.reason}</span>
                        : <span className="inline-flex items-center gap-1 italic text-fg-3">{t("scope.noReason")}
                          {edit && <Link to="/app/settings?tab=platform" className="inline-flex items-center gap-0.5 not-italic text-accent hover:underline"><Pencil className="h-3 w-3" />{t("scope.addReason")}</Link>}
                        </span>}
                  </p>
                </li>
              ))}
              {!d.excluded.items.length && <li className="px-3 py-2 text-xs text-fg-3">{t("scope.noExclusion")}</li>}
            </ul>
            {d.excluded.items.length > SHOWN && (
              <button type="button" onClick={() => setAll((a) => !a)} aria-expanded={all} className="mt-2 text-xs text-accent hover:underline">
                {all ? t("scope.less") : t("scope.more", { n: d.excluded.items.length - SHOWN })}
              </button>
            )}
          </section>

          <section aria-labelledby="oos-waived">
            <div className="mb-3 flex items-baseline justify-between gap-2">
              <h4 id="oos-waived" className="flex items-center gap-1.5 text-sm font-semibold"><ShieldOff className="h-4 w-4 text-fg-3" />{t("scope.waived")}</h4>
              <Link to={`/app/inventory?exemptions=1${accountId ? `&account_id=${accountId}` : ""}`} className="text-xs text-accent hover:underline">{t("scope.waivedDetail")}</Link>
            </div>
            <div className="mb-3 grid grid-cols-3 gap-2">
              {([["scope.waivedTotal", d.waived.total, null], ["waivers.byTagrail", d.waived.tagrail, Bot], ["waivers.manual", d.waived.user, User]] as const).map(([k, v, Icon]) => (
                <div key={k} className="rounded-xl border border-line bg-panel-2/40 px-3 py-2">
                  <div className="flex items-center gap-1 text-2xs text-fg-3">{Icon && <Icon className="h-3 w-3" />}{t(k)}</div>
                  <div className="font-display text-lg font-semibold tabular-nums">{fmtNumber(v, locale)}</div>
                </div>
              ))}
            </div>
            {!d.waived.total ? <p className="text-xs text-fg-3">{t("waivers.empty")}</p> : (
              <>
                <div className="label mb-1.5">{t("scope.causes")}</div>
                <ul className="space-y-1.5">
                  {d.waived.reasons.map((r) => (
                    <li key={r.reason} className="rounded-lg border border-line p-2 text-xs">
                      <div className="flex items-start gap-2">
                        <span className="font-mono font-semibold text-fg">{fmtNumber(r.count, locale)}</span>
                        <span className="min-w-0 flex-1 break-words text-fg-2">{r.reason}</span>
                      </div>
                      {r.types?.length ? (
                        <div className="mt-1 flex flex-wrap gap-1 pl-6">
                          {r.types.map((x) => <span key={x.type} className="font-mono text-2xs text-fg-3">{x.type} ({x.count})</span>)}
                        </div>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </>
            )}
          </section>
        </div>
      )}
    </Card>
  );
}
