import { useQuery } from "@tanstack/react-query";
import { Bot, ChevronDown, ChevronRight, ExternalLink, RotateCcw, ShieldOff, User } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Select } from "../../components/ui/Field";
import { Drawer } from "../../components/ui/Modal";
import { EmptyState, ErrorState, LoadingBlock } from "../../components/ui/States";
import { useI18n, type TKey } from "../../i18n";
import { api, type WaiverLiftScope, type WaiverSummary } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { fmtDate, fmtNumber } from "../../lib/format";
import { LiftWaiversModal } from "./LiftWaiversModal";

const PAGE = 50;

function Origin({ by }: { by: string | null }) {
  const { t } = useI18n();
  return by === "tagrail"
    ? <span className="inline-flex items-center gap-1 text-2xs text-accent-2"><Bot className="h-3 w-3" />{t("waivers.byTagrail")}</span>
    : <span className="inline-flex items-center gap-1 text-2xs text-fg-2"><User className="h-3 w-3" />{by ?? "?"}</span>;
}

function TypeResources({ type, accountId, reasons, onOpen }: {
  type: string; accountId: string; reasons: WaiverSummary["types"][number]["reasons"]; onOpen: (id: string) => void;
}) {
  const { t, locale } = useI18n();
  const [reason, setReason] = useState("");
  const [limit, setLimit] = useState(PAGE);
  const q = useQuery({
    queryKey: ["waiver-resources", type, accountId, reason, limit],
    queryFn: () => api.inventory.waiverResources({ resource_type: type, account_id: accountId || undefined, reason: reason || undefined, limit }),
    placeholderData: (p) => p,
  });
  const items = q.data?.items ?? [];
  return (
    <div className="space-y-3 border-t border-line bg-panel-2/30 px-4 py-3">
      <div>
        <div className="mb-1.5 text-2xs font-medium uppercase tracking-wide text-fg-3">{t("waivers.reasons")}</div>
        <div className="flex flex-wrap gap-1.5" role="group" aria-label={t("waivers.reasons")}>
          {reasons.map((r) => (
            <button key={r.reason} type="button" aria-pressed={reason === r.reason} onClick={() => { setReason(reason === r.reason ? "" : r.reason); setLimit(PAGE); }}
              className={cn("max-w-full rounded-lg border px-2 py-1 text-left text-2xs transition",
                reason === r.reason ? "border-accent bg-accent/10 text-fg" : "border-line-strong text-fg-2 hover:text-fg")}>
              <span className="font-mono font-semibold">{r.count}</span> <span className="break-words">{r.reason}</span>
            </button>
          ))}
        </div>
      </div>
      {q.isPending ? <LoadingBlock rows={3} /> : (
        <>
          <ul className="divide-y divide-line rounded-xl border border-line bg-panel">
            {items.map((r) => (
              <li key={r.id}>
                <button type="button" onClick={() => onOpen(r.id)} className="w-full px-3 py-2 text-left hover:bg-panel-2/60">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-sm font-medium">{r.name || r.resource_id}</span>
                    <Origin by={r.waiver_by} />
                  </div>
                  <div className="text-2xs text-fg-3">
                    {r.account_name ?? r.aws_account_id ?? "—"} · {r.region || "global"}
                    {r.waiver_until && ` · ${t("waivers.until", { d: fmtDate(r.waiver_until, locale, false) })}`}
                  </div>
                  <div className="mt-0.5 break-words text-xs text-fg-2">{r.waiver_reason || "—"}</div>
                </button>
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap items-center gap-2 text-2xs text-fg-3">
            {t("waivers.shown", { n: fmtNumber(items.length, locale), total: fmtNumber(q.data?.total ?? 0, locale) })}
            {(q.data?.total ?? 0) > items.length && <Button size="xs" variant="ghost" onClick={() => setLimit((l) => l + PAGE)}>{t("waivers.more")}</Button>}
          </div>
        </>
      )}
    </div>
  );
}

/** Exempted resources by resource type: how many, why, who exempted them, and the resources themselves. */
export function WaiversDrawer({ onClose, onOpenResource, initialAccount = "" }: { onClose: () => void; onOpenResource: (id: string) => void; initialAccount?: string }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const [accountId, setAccountId] = useState(initialAccount);
  const [open, setOpen] = useState<string | null>(null);
  const [lift, setLift] = useState<WaiverLiftScope | null>(null);
  const q = useQuery({ queryKey: ["waivers", accountId], queryFn: () => api.inventory.waivers(accountId || undefined), placeholderData: (p) => p });
  const s = q.data;
  const max = Math.max(1, ...(s?.types.map((g) => g.count) ?? [1]));
  return (
    <Drawer open onClose={onClose} width="max-w-3xl" title={<span className="flex items-center gap-2"><ShieldOff className="h-5 w-5 text-accent-2" />{t("waivers.title")}</span>}
      subtitle={t("waivers.subtitle")}>
      {q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} retryLabel={t("common.retry")} /> : !s ? <LoadingBlock rows={6} /> : (
        <div className="space-y-5">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <dl className="grid flex-1 grid-cols-3 gap-2">
              {([["waivers.total", s.total, ""], ["waivers.auto", s.tagrail, "text-accent-2"], ["waivers.manual", s.user, ""]] as const).map(([k, v, c]) => (
                <div key={k} className="rounded-xl border border-line bg-panel-2/40 px-3 py-2">
                  <dt className="text-2xs text-fg-3">{t(k)}</dt>
                  <dd className={cn("font-display text-xl font-semibold tabular-nums", c)}>{fmtNumber(v, locale)}</dd>
                </div>
              ))}
            </dl>
            <Select className="h-9 w-auto text-xs" value={accountId} onChange={(e) => { setAccountId(e.target.value); setOpen(null); }} aria-label={t("inventory.allAccounts")}>
              <option value="">{t("inventory.allAccounts")}</option>
              {s.accounts.map((a) => <option key={a.account_id} value={a.account_id}>{a.name} ({a.count})</option>)}
            </Select>
          </div>

          {s.causes.length > 0 && (
            <section aria-labelledby="waivers-by-cause" className="rounded-xl border border-line">
              <h3 id="waivers-by-cause" className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line px-4 py-2 text-sm font-semibold">
                <span className="flex items-center gap-1.5"><Bot className="h-4 w-4 text-accent-2" />{t("waivers.byCause")}</span>
                <span className="text-2xs font-normal text-fg-3">{t("waivers.review", { d: s.review_days })}</span>
              </h3>
              <ul className="divide-y divide-line">
                {s.causes.map((c) => {
                  const label = t(`awsErrors.cause.${c.cause}` as TKey);
                  return (
                    <li key={c.cause} className="flex items-center justify-between gap-3 px-4 py-2">
                      <span className="flex min-w-0 flex-wrap items-center gap-2">
                        <Badge tone={c.retryable ? "violet" : "warn"}>{label}</Badge>
                        <span className="font-mono text-sm font-semibold tabular-nums">{fmtNumber(c.count, locale)}</span>
                        {!c.retryable && <span className="text-2xs text-warn">{t("waivers.notRetryable")}</span>}
                      </span>
                      {can("inventory:waive") && (
                        <Button size="xs" variant="secondary" icon={<RotateCcw className="h-3.5 w-3.5" />} aria-label={t("waivers.liftAria", { cause: label })}
                          onClick={() => setLift({ cause: c.cause, account_id: accountId || undefined })}>
                          {t("waivers.lift")}
                        </Button>
                      )}
                    </li>
                  );
                })}
              </ul>
            </section>
          )}

          {!s.types.length ? <EmptyState icon={<ShieldOff />} title={t("waivers.emptyTitle")} description={t("waivers.empty")} /> : (
            <ul className="space-y-2">
              {s.types.map((g) => {
                const expanded = open === g.resource_type;
                return (
                  <li key={g.resource_type} className="overflow-hidden rounded-xl border border-line">
                    <button type="button" aria-expanded={expanded} onClick={() => setOpen(expanded ? null : g.resource_type)}
                      className="grid w-full grid-cols-[16px_minmax(0,1fr)_auto] items-center gap-3 px-4 py-3 text-left hover:bg-panel-2/50">
                      {expanded ? <ChevronDown className="h-4 w-4 text-fg-3" /> : <ChevronRight className="h-4 w-4 text-fg-3" />}
                      <span className="min-w-0">
                        <span className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-sm font-medium">{g.resource_type}</span>
                          {g.tagrail > 0 && <Badge tone="violet"><Bot className="h-3 w-3" />{g.tagrail}</Badge>}
                          {g.user > 0 && <Badge><User className="h-3 w-3" />{g.user}</Badge>}
                          <span className="text-2xs text-fg-3">{t("waivers.accounts", { n: g.accounts })}</span>
                        </span>
                        <span className="mt-1 block truncate text-2xs text-fg-2" title={g.reasons[0]?.reason}>
                          {g.reasons[0]?.reason}{g.distinct_reasons > 1 ? ` ${t("waivers.otherReasons", { n: g.distinct_reasons - 1 })}` : ""}
                        </span>
                        <span className="mt-1.5 block h-1 rounded-full bg-line/60" aria-hidden>
                          <span className="block h-full rounded-full bg-accent-2/70" style={{ width: `${(100 * g.count) / max}%` }} />
                        </span>
                      </span>
                      <span className="text-right">
                        <span className="block font-display text-lg font-semibold tabular-nums">{fmtNumber(g.count, locale)}</span>
                        <span className="text-2xs text-fg-3">{t("waivers.resources")}</span>
                      </span>
                    </button>
                    {expanded && (
                      <>
                        <TypeResources type={g.resource_type} accountId={accountId} reasons={g.reasons} onOpen={onOpenResource} />
                        <div className="border-t border-line px-4 py-2 text-right">
                          <Link to={`/app/inventory?waived=only&resource_type=${encodeURIComponent(g.resource_type)}${accountId ? `&account_id=${accountId}` : ""}`}
                            onClick={onClose} className="inline-flex items-center gap-1 text-xs text-accent hover:underline">
                            <ExternalLink className="h-3.5 w-3.5" />{t("waivers.inInventory")}
                          </Link>
                        </div>
                      </>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      )}
      {lift && <LiftWaiversModal scope={lift} onClose={() => setLift(null)} />}
    </Drawer>
  );
}
