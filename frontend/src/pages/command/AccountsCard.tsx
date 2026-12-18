import { ArrowDownRight, ArrowUpRight, Building2, Minus, Search } from "lucide-react";
import { useMemo, useState, type KeyboardEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { Sparkline } from "../../components/charts/Sparkline";
import { Card, CardHeader } from "../../components/ui/Card";
import { MiniBar } from "../../components/ui/Charts";
import { Segmented } from "../../components/ui/Field";
import { EmptyState, LoadingBlock } from "../../components/ui/States";
import { useI18n } from "../../i18n";
import type { AccountTrend, AccountTrends, Overview } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { fmtDate, fmtNumber, fmtPct } from "../../lib/format";

type Row = Overview["by_account"][number];
type Sort = "worst" | "drop" | "name";
type Filter = "" | "under60" | "falling";

const drop = (tr: AccountTrend | undefined) => tr?.delta_7d?.rate ?? null;
const isFalling = (tr: AccountTrend | undefined) => (drop(tr) ?? 0) < 0;

/** Δ over 7 days: arrow and sign, never the colour alone; "—" until there is enough history. */
function Delta({ trend }: { trend: AccountTrend | undefined }) {
  const { t, locale } = useI18n();
  const d = drop(trend);
  if (d === null || !trend?.delta_7d) {
    return <span className="w-12 text-right font-mono text-2xs text-fg-3" title={trend ? t("command.accountsNoTrend") : undefined}>—</span>;
  }
  const Icon = d > 0 ? ArrowUpRight : d < 0 ? ArrowDownRight : Minus;
  return (
    <span title={t("command.accountsDelta", { date: fmtDate(trend.delta_7d.vs, locale, false) })}
      className={cn("flex w-12 items-center justify-end gap-0.5 font-mono text-2xs", d > 0 ? "text-ok" : d < 0 ? "text-bad" : "text-fg-3")}>
      <Icon className="h-3 w-3" aria-hidden />{d > 0 ? "+" : d < 0 ? "−" : ""}{fmtNumber(Math.abs(d), locale, 1)}
    </span>
  );
}

const isLow = (a: Row) => a.rate !== null && a.rate < 60;
// Full-width rows line up as a table from lg: name | resources | rate | Δ | 30 days.
const COLS = "lg:grid lg:grid-cols-[minmax(14rem,1fr)_6rem_minmax(10rem,16rem)_5rem_8rem] lg:gap-4";

const maskId = (id: string | null | undefined) => (id && id.length > 8 ? `${id.slice(0, 4)}…${id.slice(-4)}` : id ?? "");

/** Every account of the dashboard scope: search, sort, keyboard navigation; a click filters the page on the account.
 *  `aside` sits on the right from xl (services), below the list otherwise. */
export function AccountsCard({ rows, trends, selected, onSelect, aside }: {
  rows: Row[] | undefined; trends: AccountTrends | undefined; selected: string; onSelect: (id: string) => void; aside?: ReactNode;
}) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<Sort>("worst");
  const [filter, setFilter] = useState<Filter>("");

  const byId = useMemo(() => new Map((trends?.accounts ?? []).map((a) => [a.account_id, a])), [trends]);
  const lowCount = (rows ?? []).filter(isLow).length;
  const fallingCount = (rows ?? []).filter((a) => isFalling(byId.get(a.account_id))).length;
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = (rows ?? []).filter((a) =>
      (!q || a.name.toLowerCase().includes(q) || (a.aws_account_id ?? "").includes(q)) &&
      (filter !== "under60" || isLow(a)) && (filter !== "falling" || isFalling(byId.get(a.account_id))));
    if (sort === "name") return [...list].sort((a, b) => a.name.localeCompare(b.name, locale));
    const worst = (a: Row, b: Row) => (a.rate ?? 101) - (b.rate ?? 101);
    if (sort === "drop") {
      // Steepest drop first; accounts without a Δ go last.
      const key = (a: Row) => drop(byId.get(a.account_id)) ?? Infinity;
      return [...list].sort((a, b) => (key(a) === key(b) ? worst(a, b) : key(a) - key(b)));
    }
    return [...list].sort(worst);
  }, [rows, byId, query, sort, filter, locale]);
  const toggle = (f: Filter) => setFilter((v) => (v === f ? "" : f));

  // ↑/↓ move between rows; Enter is the button's own click.
  const onKeyDown = (e: KeyboardEvent<HTMLUListElement>) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const buttons = [...e.currentTarget.querySelectorAll<HTMLButtonElement>("button[data-row]")];
    const i = buttons.indexOf(document.activeElement as HTMLButtonElement);
    const next = buttons[e.key === "ArrowDown" ? Math.min(i + 1, buttons.length - 1) : Math.max(i - 1, 0)];
    if (next) { e.preventDefault(); next.focus(); }
  };

  return (
    <Card>
      <CardHeader
        title={rows ? t("command.accountsN", { n: rows.length }) : t("command.byAccount")}
        icon={<Building2 className="h-4 w-4" />}
        actions={<Link to="/app/accounts" className="text-xs text-accent hover:underline">{t("common.manage")}</Link>}
      />
      {!rows ? <div className="p-4"><LoadingBlock rows={3} /></div> : rows.length === 0 ? (
        <EmptyState className="py-8" title={t("command.noAccounts")}
          action={can("accounts:write") && <Link to="/app/accounts?new=1" className="text-xs text-accent hover:underline">{t("accounts.new")}</Link>} />
      ) : (
        <div className={cn("grid", aside && "xl:grid-cols-[minmax(0,64rem)_minmax(18rem,1fr)]")}>
          <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2 px-4 pt-3">
            <div className="relative min-w-0 flex-1">
              <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-3" />
              <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("command.accountsSearch")}
                aria-label={t("command.accountsSearch")} className="field h-8 pl-7 text-xs" />
            </div>
            <Segmented size="sm" value={sort} onChange={setSort}
              options={[{ value: "worst", label: t("command.accountsSortWorst") }, { value: "drop", label: t("command.accountsSortDrop") },
                { value: "name", label: t("command.accountsSortName") }]} />
          </div>
          <div className="hidden items-center gap-1 px-2 pt-3 text-2xs text-fg-3 lg:flex" aria-hidden>
            <div className={cn("flex-1 px-2", COLS)}>
              <span>{t("command.accountsColName")}</span>
              <span className="text-right">{t("command.accountsColResources")}</span>
              <span>{t("command.accountsColRate")}</span>
              <span className="text-right">{t("command.accountsColDelta")}</span>
              <span>{t("command.accountsColTrend")}</span>
            </div>
            <span className="w-[1.375rem]" />
          </div>
          <div className="relative">
            <ul className="max-h-[22rem] space-y-0.5 overflow-y-auto p-2 pb-6" onKeyDown={onKeyDown} aria-label={t("command.accountsKeys")}>
              {shown.length === 0 ? <li className="px-2 py-6 text-center text-xs text-fg-3">{t("command.accountsNoMatch")}</li> : shown.map((a) => (
                <li key={a.account_id} className="group flex items-center gap-1">
                  <button type="button" data-row title={t("command.filterAccount")} aria-current={a.account_id === selected || undefined}
                    onClick={() => onSelect(a.account_id === selected ? "" : a.account_id)}
                    className={cn("flex min-w-0 flex-1 items-center justify-between gap-3 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-panel-2 focus-visible:bg-panel-2",
                      COLS, a.account_id === selected && "bg-panel-2 ring-1 ring-accent/40")}>
                    <span className="min-w-0">
                      <span className="block truncate">{a.name}</span>
                      {a.aws_account_id && <span className="block font-mono text-2xs text-fg-3" title={a.aws_account_id}>{maskId(a.aws_account_id)}</span>}
                    </span>
                    <span className="flex shrink-0 items-center gap-3 lg:contents">
                      <span className="text-right text-2xs tabular-nums text-fg-3">{fmtNumber(a.total, locale)}</span>
                      <MiniBar value={a.rate} />
                      <span className="flex justify-end"><Delta trend={byId.get(a.account_id)} /></span>
                      <AccountSpark trend={byId.get(a.account_id)} />
                    </span>
                  </button>
                  <Link to={`/app/accounts?account=${encodeURIComponent(a.account_id)}`} title={t("command.accountsOpen")} aria-label={t("command.accountsOpen")}
                    className="rounded p-1 text-fg-3 opacity-0 hover:text-accent focus-visible:opacity-100 group-hover:opacity-100">
                    <ArrowUpRight className="h-3.5 w-3.5" />
                  </Link>
                </li>
              ))}
            </ul>
            <div className="pointer-events-none absolute inset-x-0 bottom-0 h-6 bg-gradient-to-t from-panel to-transparent" />
          </div>
          {(lowCount > 0 || fallingCount > 0) && (
            <div className="flex flex-wrap items-center gap-1.5 px-4 pb-3 text-2xs">
              {lowCount > 0 && (
                <button type="button" onClick={() => toggle("under60")} aria-pressed={filter === "under60"}
                  className={cn("rounded-md border px-2 py-0.5 hover:border-accent/40", filter === "under60" ? "border-accent/40 text-accent" : "border-line text-bad")}>
                  {t("command.accountsUnder60", { n: lowCount })}
                </button>
              )}
              {fallingCount > 0 && (
                <button type="button" onClick={() => toggle("falling")} aria-pressed={filter === "falling"}
                  className={cn("flex items-center gap-1 rounded-md border px-2 py-0.5 hover:border-accent/40", filter === "falling" ? "border-accent/40 text-accent" : "border-line text-bad")}>
                  <ArrowDownRight className="h-3 w-3" aria-hidden />{t("command.accountsFalling", { n: fallingCount })}
                </button>
              )}
              {filter && (
                <button type="button" onClick={() => setFilter("")} className="rounded-md px-2 py-0.5 text-fg-3 hover:text-accent">
                  {t("command.accountsAll")}
                </button>
              )}
            </div>
          )}
          </div>
          {aside && <div className="border-t border-line p-4 xl:border-l xl:border-t-0">{aside}</div>}
        </div>
      )}
    </Card>
  );
}

function AccountSpark({ trend }: { trend: AccountTrend | undefined }) {
  const { t, locale } = useI18n();
  const points = (trend?.rate ?? []).filter((v): v is number => v !== null);
  if (!trend || points.length === 0) return <span className="w-[60px]" aria-hidden />;
  const label = points.length === 1 ? t("command.accountsNoTrend")
    : t("command.accountsSpark", { from: fmtPct(points[0], locale), to: fmtPct(points[points.length - 1], locale) });
  // 60×18 in the compact layout, 120×24 once the rows span the card (only one is ever displayed).
  return (
    <>
      <Sparkline values={trend.rate} label={label} className="lg:hidden" />
      <Sparkline values={trend.rate} label={label} width={120} height={24} className="hidden lg:block" />
    </>
  );
}
