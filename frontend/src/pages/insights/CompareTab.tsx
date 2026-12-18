import { keepPreviousData, useInfiniteQuery, useQuery } from "@tanstack/react-query";
import {
  AlertOctagon, AlertTriangle, ArrowDownRight, ArrowRight, ArrowUpRight, Boxes, CheckCircle2, ChevronRight, GitCompare, Minus, Plus, Radar,
  History, Repeat2, ShieldCheck, Trash2, Wrench,
} from "lucide-react";
import { Fragment, useCallback, useMemo, useState, type ReactNode } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { CascadeChart } from "../../components/charts/Charts";
import { useScanCenter } from "../../components/scan/useScanCenter";
import { scopeNames } from "../../components/scan/scope";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { BarList } from "../../components/ui/Charts";
import { Segmented, Input, Select, Toggle } from "../../components/ui/Field";
import { Th } from "../../components/ui/Layout";
import { Drawer } from "../../components/ui/Modal";
import { Busy, EmptyState, ErrorState, LoadingBlock } from "../../components/ui/States";
import { useI18n, type TKey } from "../../i18n";
import {
  api, type Cascade, type CascadeKind, type CascadeStep, type CompareAccount, type CompareBasis, type CompareCounts, type CompareDrillKind,
  type CompareKind, type CompareSnapshot, type CompareWindow, type Scan, type ScanCompare,
} from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { fmtDate, fmtNumber, fmtRelative, fmtSigned } from "../../lib/format";
import { RestoreBadge, RevertBar, RevertModal } from "../remediation/RevertRegressions";

type Mode = "net" | "flow";
type Shortcut = "prev" | "day" | "week";
type FleetShortcut = "day" | "week" | "month";
const DAY_MS = 24 * 3600 * 1000;
const FLEET_DAYS: Record<FleetShortcut, number> = { day: 1, week: 7, month: 30 };

/** A resolved comparison: the window sent to the API and the A / B instants shown to the user. */
interface Span { w: CompareWindow; a: string; b: string }

const isoDay = (d: Date) => d.toISOString().slice(0, 10);
const endOfDay = (day: string) => `${day}T23:59:59Z`;

/** Kinds shown as account columns / breakdown chips, in reading order. Tone: what the change means for compliance. */
const COLUMNS: { kind: CompareKind; tone: "ok" | "bad" | "neutral"; icon: ReactNode }[] = [
  { kind: "discovered", tone: "neutral", icon: <Plus className="h-3 w-3" /> },
  { kind: "deleted", tone: "neutral", icon: <Trash2 className="h-3 w-3" /> },
  { kind: "regression", tone: "bad", icon: <AlertOctagon className="h-3 w-3" /> },
  { kind: "fixed", tone: "ok", icon: <CheckCircle2 className="h-3 w-3" /> },
  { kind: "remediated", tone: "ok", icon: <Wrench className="h-3 w-3" /> },
  { kind: "rescored", tone: "neutral", icon: <Repeat2 className="h-3 w-3" /> },
];
const SECONDARY: CompareKind[] = ["resolved_in_window", "ephemeral", "tags_changed", "rolled_back"];

interface DrillState {
  kind: CompareDrillKind; account_id?: string; account?: string; resource_type?: string; dimension?: string;
  /** Cascade drill: every event of the kind (flow), whatever the net / flow switch. */
  flow?: boolean;
  /** Waivers step: switch between waived and lifted. */
  waivers?: boolean;
}

const isDrillable = (k: CascadeKind) => k !== "other" && k !== "accounts_in" && k !== "accounts_out";
const cascadeDrill = (k: CascadeKind): DrillState =>
  ({ kind: k === "waivers" ? "waived" : (k as CompareDrillKind), flow: true, waivers: k === "waivers" });

export function CompareTab() {
  const { t, locale } = useI18n();
  const [params, setParams] = useSearchParams();
  const basis: CompareBasis = params.get("basis") === "scans" ? "scans" : "fleet";
  const from = params.get("from") ?? undefined;
  const to = params.get("to") ?? undefined;
  const atFrom = params.get("at_from") ?? undefined;
  const atTo = params.get("at_to") ?? undefined;
  const mode: Mode = params.get("mode") === "flow" ? "flow" : "net";
  const [drill, setDrill] = useState<DrillState | null>(null);
  const scanCenter = useScanCenter();

  const set = (patch: Record<string, string | undefined>) => setParams((p) => {
    const n = new URLSearchParams(p);
    for (const [k, v] of Object.entries(patch)) {
      if (v) n.set(k, v);
      else n.delete(k);
    }
    return n;
  }, { replace: true });

  const scans = useQuery({ queryKey: ["scans", "history"], queryFn: () => api.scans.list(50) });
  const asked: CompareWindow = basis === "fleet"
    ? { basis, at_from: atFrom ? endOfDay(atFrom) : undefined, at_to: atTo ? endOfDay(atTo) : undefined }
    : { basis, from, to };
  const badRange = basis === "fleet" && !!atFrom && !!atTo && atFrom >= atTo;
  const q = useQuery({
    queryKey: ["scans", "compare", asked, "explain"], queryFn: () => api.scans.compare(asked, undefined, true), placeholderData: keepPreviousData, enabled: !badRange,
  });
  const finished = useMemo(() => (scans.data ?? []).filter((s) => s.status === "success" || s.status === "partial"), [scans.data]);

  const basisSwitch = (
    <Segmented size="sm" value={basis} onChange={(b) => set({ basis: b === "fleet" ? undefined : b, from: undefined, to: undefined, at_from: undefined, at_to: undefined })}
      options={[
        { value: "fleet", label: t("insights.compare.basisFleet") },
        { value: "scans", label: t("insights.compare.basisScans") },
      ]} />
  );
  const today = isoDay(new Date());
  const fleetPickers = (
    <>
      <label className="min-w-[10rem]">
        <span className="label mb-1 block">{t("insights.compare.atFrom")}</span>
        <Input type="date" max={today} value={atFrom ?? (q.data?.at_from ?? "").slice(0, 10)} onChange={(e) => set({ at_from: e.target.value || undefined })} />
      </label>
      <ArrowRight className="mb-2.5 h-4 w-4 text-fg-3" />
      <label className="min-w-[10rem]">
        <span className="label mb-1 block">{t("insights.compare.atTo")}</span>
        <Input type="date" max={today} value={atTo ?? ""} placeholder={t("insights.compare.now")}
          onChange={(e) => set({ at_to: e.target.value && e.target.value < today ? e.target.value : undefined })} />
      </label>
      <div className="flex flex-wrap items-center gap-2 pb-0.5">
        <Segmented size="sm" value={"" as FleetShortcut} onChange={(s) => set({
          at_to: undefined, at_from: isoDay(new Date(Date.now() - FLEET_DAYS[s] * DAY_MS)),
        })} options={[
          { value: "day", label: t("insights.compare.vsDay") },
          { value: "week", label: t("insights.compare.vsWeek") },
          { value: "month", label: t("insights.compare.vsMonth") },
        ]} />
      </div>
    </>
  );
  const modeSwitch = (
    <Segmented size="sm" value={mode} onChange={(m) => set({ mode: m === "net" ? undefined : m })} options={[
      { value: "net", label: t("insights.compare.net") },
      { value: "flow", label: t("insights.compare.flow") },
    ]} />
  );

  if (badRange) {
    return (
      <div className="space-y-5">
        <Card className="p-4"><div className="flex flex-wrap items-end gap-3">{basisSwitch}{fleetPickers}</div></Card>
        <Card><EmptyState icon={<GitCompare />} title={t("insights.compare.badRange")} /></Card>
      </div>
    );
  }
  if (q.isError) return <ErrorState error={q.error} />;
  if (q.isPending || scans.isPending) return <LoadingBlock rows={6} />;
  const d = q.data;
  if (d.empty || !d.totals || !d.net || !d.flow || !d.by_account || (basis === "scans" && (!d.from || !d.to))) {
    const fleet = basis === "fleet";
    return (
      <div className="space-y-5">
        <Card className="p-4"><div className="flex flex-wrap items-end gap-3">{basisSwitch}{fleet && fleetPickers}</div></Card>
        <Card>
          <EmptyState icon={<GitCompare />} title={t(fleet ? "insights.compare.noStateTitle" : "insights.compare.emptyTitle")}
            description={fleet ? undefined : t("insights.compare.emptyText")}
            action={<Button size="sm" variant="secondary" icon={<Radar className="h-4 w-4" />} onClick={() => scanCenter.open("new")}>{t("scanCenter.open")}</Button>} />
        </Card>
      </div>
    );
  }
  const span: Span = basis === "fleet"
    ? { w: { basis, at_from: d.at_from, at_to: d.at_to }, a: d.at_from!, b: d.at_to! }
    : { w: { basis, from: d.from!.id, to: d.to!.id }, a: d.from!.started_at, b: d.to!.started_at };
  const A = d.from;
  const B = d.to;
  const c = mode === "net" ? d.net : d.flow;
  const nothing = COLUMNS.every((col) => !c[col.kind]) && SECONDARY.every((k) => !c[k]);

  const shortcut = (s: Shortcut) => {
    if (!B) return;
    if (s === "prev") return set({ from: undefined });
    const target = Date.parse(B.started_at) - (s === "day" ? 20 * 3600 * 1000 : 7 * DAY_MS);
    const pick = finished.find((x) => Date.parse(x.started_at) <= target);
    if (pick) set({ from: pick.id });
  };

  return (
    <div className="space-y-5">
      <Card className="p-4">
        <div className="flex flex-wrap items-end gap-3">
          <div className="pb-0.5">{basisSwitch}</div>
          {basis === "fleet" ? fleetPickers : A && B && (
            <>
              <ScanSelect label={t("insights.compare.from")} value={A.id} scans={finished} disabled={(s) => Date.parse(s.started_at) >= Date.parse(B.started_at)}
                onChange={(id) => set({ from: id })} />
              <ArrowRight className="mb-2.5 h-4 w-4 text-fg-3" />
              <ScanSelect label={t("insights.compare.to")} value={B.id} scans={finished} disabled={(s) => Date.parse(s.started_at) <= Date.parse(A.started_at)}
                onChange={(id) => set({ to: id })} />
              <div className="flex flex-wrap items-center gap-2 pb-0.5">
                <Segmented size="sm" value={"" as Shortcut} onChange={shortcut} options={[
                  { value: "prev", label: t("insights.compare.vsPrevious") },
                  { value: "day", label: t("insights.compare.vsDay") },
                  { value: "week", label: t("insights.compare.vsWeek") },
                ]} />
              </div>
            </>
          )}
          <div className="ml-auto pb-0.5">{modeSwitch}</div>
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-2 text-2xs text-fg-3">
          {basis === "fleet" ? (
            <span>{t("insights.compare.fleetSummary", {
              n: d.scope?.accounts ?? 0, stale: d.scope?.not_rescanned?.length ?? 0,
              from: fmtDate(span.a, locale), to: fmtDate(span.b, locale),
            })}</span>
          ) : (
            <span>{t("insights.compare.window", { n: d.scans_in_window ?? 0, from: fmtRelative(span.a, locale), to: fmtRelative(span.b, locale) })}</span>
          )}
          <span>·</span>
          <span>{t(mode === "net" ? "insights.compare.netHint" : "insights.compare.flowHint")}</span>
          {basis === "scans" && d.scope?.partial_overlap && (
            <Badge tone="warn">{t("insights.compare.partialScope", { n: d.scope.accounts })}</Badge>
          )}
          {basis === "fleet" && d.scope?.only_b.map((n) => <Badge key={`b-${n}`} tone="accent">{n} · {t("insights.compare.entered")}</Badge>)}
          {basis === "fleet" && d.scope?.only_a.map((n) => <Badge key={`a-${n}`} tone="neutral">{n} · {t("insights.compare.left")}</Badge>)}
        </div>
      </Card>

      <Busy busy={q.isFetching}>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 xl:grid-cols-7">
          <DeltaCard icon={<Boxes className="h-4 w-4" />} label={t("insights.compare.resources")} a={d.totals.a.total} b={d.totals.b.total} neutral />
          <DeltaCard icon={<ShieldCheck className="h-4 w-4" />} label={t("insights.compare.score")} a={d.totals.a.score} b={d.totals.b.score} digits={1} suffix=" %" />
          {COLUMNS.slice(0, 5).map((col) => (
            <CountCard key={col.kind} kind={col.kind} tone={col.tone} icon={col.icon} value={c[col.kind]}
              onClick={c[col.kind] ? () => setDrill({ kind: col.kind }) : undefined} />
          ))}
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          {[...SECONDARY, "rescored" as CompareKind].filter((k) => c[k]).map((k) => (
            <button key={k} type="button" onClick={() => setDrill({ kind: k })}
              className="rounded-full border border-line bg-panel-2/40 px-3 py-1 text-xs text-fg-2 transition hover:border-accent/40 hover:text-fg">
              {t(`insights.compare.kind.${k}` as TKey)} <span className="ml-1 font-mono text-fg">{fmtNumber(c[k], locale)}</span>
            </button>
          ))}
        </div>

        {d.cascade && <CascadeCard cascade={d.cascade} scope={d.scope} onDrill={setDrill} />}

        {nothing ? (
          <Card className="mt-5"><EmptyState icon={<CheckCircle2 />} title={t("insights.compare.nothing")} /></Card>
        ) : (
          <AccountsTable accounts={d.by_account} mode={mode} span={span} onDrill={setDrill} />
        )}
      </Busy>

      {drill && <DrillDrawer drill={drill} span={span} mode={mode} onClose={() => setDrill(null)} />}
    </div>
  );
}

function CascadeCard({ cascade, scope, onDrill }: { cascade: Cascade; scope: ScanCompare["scope"]; onDrill: (d: DrillState) => void }) {
  const { t, locale } = useI18n();
  const label = useCallback((k: CascadeKind) => t(`insights.compare.cascade.step.${k}` as TKey), [t]);
  const note = useCallback((s: CascadeStep) => (
    s.kind === "other" ? t("insights.compare.cascade.otherHint")
      : s.kind === "accounts_in" ? scope?.only_b.join(", ")
        : s.kind === "accounts_out" ? scope?.only_a.join(", ") : undefined
  ), [t, scope]);
  const pick = useCallback((k: CascadeKind) => onDrill(cascadeDrill(k)), [onDrill]);
  const { steps } = cascade;
  const d = cascade.b.rate - cascade.a.rate;
  const still = Math.abs(d) < 0.005;
  const other = steps.find((s) => s.kind === "other");
  const sumAbs = steps.reduce((n, s) => n + Math.abs(s.d_rate), 0);
  const dominant = other && Math.abs(other.d_rate) >= 0.05 && Math.abs(other.d_rate) >= 0.5 * sumAbs;
  const rate = (v: number) => fmtNumber(v, locale, 2);
  return (
    <Card className="mt-5 p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold">{t("insights.compare.cascade.title")}</h3>
          <p className="text-xs text-fg-2">
            {still && steps.length ? t("insights.compare.cascade.offset") : t("insights.compare.cascade.subtitle", { a: rate(cascade.a.rate), b: rate(cascade.b.rate) })}
          </p>
          <p className="text-2xs text-fg-3">{t("insights.compare.cascade.rateHint")}</p>
        </div>
        <Badge tone={still ? "neutral" : d > 0 ? "ok" : "bad"}>{t("insights.compare.cascade.pt", { v: fmtSigned(d, locale, 2) })}</Badge>
      </div>
      {steps.length === 0 ? (
        <p className="mt-3 flex items-center gap-2 text-sm text-fg-2">
          <CheckCircle2 className="h-4 w-4 text-ok" />{t("insights.compare.cascade.stable", { rate: rate(cascade.b.rate) })}
        </p>
      ) : (
        <div className="mt-3"><CascadeChart cascade={cascade} label={label} drillable={isDrillable} note={note} onPick={pick} /></div>
      )}
      {dominant && (
        <div className="mt-3 flex items-start gap-2 rounded-lg border border-warn/30 bg-warn/10 px-3 py-2 text-xs text-fg-2">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
          {t("insights.compare.cascade.otherDominant", { d: fmtSigned(other.d_rate, locale, 2) })}
        </div>
      )}
    </Card>
  );
}

function AccountPhrase({ account, cascade, onDrill }: { account: CompareAccount; cascade: Cascade; onDrill: (d: DrillState) => void }) {
  const { t, locale } = useI18n();
  const d = cascade.b.rate - cascade.a.rate;
  const ranked = cascade.steps.filter((s) => Math.round(s.d_rate * 100) !== 0).sort((x, y) => Math.abs(y.d_rate) - Math.abs(x.d_rate));
  const shown = ranked.filter((s) => Math.abs(s.d_rate) >= 0.05).slice(0, 3);
  if (Math.abs(d) < 0.05 && !shown.length) return null;
  const rest = ranked.length - shown.length;
  const tone = (v: number) => (v >= 0 ? "text-ok" : "text-bad");
  return (
    <span className="ml-6 block text-2xs font-normal text-fg-3">
      <span className={cn("font-mono font-semibold", tone(d))}>{t("insights.compare.cascade.pt", { v: fmtSigned(d, locale, 2) })}</span>
      {shown.length > 0 && " — "}
      {shown.map((s, i) => {
        const body = (
          <>
            {t(`insights.compare.cascade.step.${s.kind}` as TKey).toLowerCase()}{s.events > 0 && ` (${fmtNumber(s.events, locale)})`}{" "}
            <span className={cn("font-mono", s.kind === "other" ? "text-fg-2" : tone(s.d_rate))}>{fmtSigned(s.d_rate, locale, 2)}</span>
          </>
        );
        return (
          <Fragment key={s.kind}>
            {i > 0 && " · "}
            {isDrillable(s.kind) ? (
              <button type="button" className="hover:text-fg hover:underline"
                onClick={(e) => { e.stopPropagation(); onDrill({ ...cascadeDrill(s.kind), account_id: account.id, account: account.name }); }}>
                {body}
              </button>
            ) : <span title={s.kind === "other" ? t("insights.compare.cascade.otherHint") : undefined}>{body}</span>}
          </Fragment>
        );
      })}
      {rest > 0 && <> · {t("insights.compare.cascade.more", { n: rest })}</>}
    </span>
  );
}

function ScanSelect({ label, value, scans, disabled, onChange }: {
  label: string; value: string; scans: Scan[]; disabled: (s: Scan) => boolean; onChange: (id: string) => void;
}) {
  const { t, locale } = useI18n();
  const groups = [
    { key: "full", label: t("insights.compare.groupFull"), items: scans.filter((s) => s.scope_kind !== "targeted") },
    { key: "targeted", label: t("insights.compare.groupTargeted"), items: scans.filter((s) => s.scope_kind === "targeted") },
  ].filter((g) => g.items.length);
  return (
    <label className="min-w-[16rem] flex-1 sm:flex-none">
      <span className="label mb-1 block">{label}</span>
      <Select value={value} onChange={(e) => onChange(e.target.value)} className="w-full">
        {!scans.some((s) => s.id === value) && <option value={value}>{value.slice(0, 8)}</option>}
        {groups.map((g) => (
          <optgroup key={g.key} label={g.label}>
            {g.items.map((s) => (
              <option key={s.id} value={s.id} disabled={disabled(s)}>
                {fmtDate(s.started_at, locale)} · {scopeLabel(s, t)} · {fmtNumber(s.score, locale, 1)} %
              </option>
            ))}
          </optgroup>
        ))}
      </Select>
    </label>
  );
}

function scopeLabel(s: Scan, t: ReturnType<typeof useI18n>["t"]): string {
  if (s.scope_kind !== "targeted") return t("insights.compare.allAccounts");
  return `${t("scanCenter.targeted")} : ${scopeNames(s).short || s.trigger}`;
}

function Delta({ a, b, digits = 0, neutral = false, suffix = "", invert = false }: {
  a: number | null; b: number | null; digits?: number; neutral?: boolean; suffix?: string; invert?: boolean;
}) {
  const { locale } = useI18n();
  if (a === null || b === null) return null;
  const v = Math.round((b - a) * 10 ** digits) / 10 ** digits;
  if (!v) return <span className="inline-flex items-center gap-0.5 text-fg-3"><Minus className="h-3 w-3" />0</span>;
  const good = invert ? v < 0 : v > 0;
  return (
    <span className={cn("inline-flex items-center gap-0.5 font-mono", neutral ? "text-fg-2" : good ? "text-ok" : "text-bad")}>
      {v > 0 ? <ArrowUpRight className="h-3 w-3" /> : <ArrowDownRight className="h-3 w-3" />}
      {v > 0 ? "+" : ""}{fmtNumber(v, locale, digits)}{suffix}
    </span>
  );
}

function DeltaCard({ icon, label, a, b, digits = 0, suffix = "", neutral = false }: {
  icon: ReactNode; label: string; a: number | null; b: number | null; digits?: number; suffix?: string; neutral?: boolean;
}) {
  const { t, locale } = useI18n();
  const fmt = (v: number | null) => (v === null ? "—" : fmtNumber(v, locale, digits));
  return (
    <Card className="p-4" aria-label={t("insights.compare.deltaAria", { label, a: fmt(a), b: fmt(b) })}>
      <div className="flex items-center justify-between"><span className="label">{label}</span><span className="rounded-lg bg-accent/10 p-1.5 text-accent">{icon}</span></div>
      <div className="mt-3 flex min-w-0 flex-wrap items-baseline gap-x-2 font-mono">
        <span className="text-sm text-fg-3">{fmt(a)}</span>
        <ArrowRight className="h-3 w-3 shrink-0 self-center text-fg-3" />
        <span className="font-display text-xl font-semibold tracking-tight text-fg 2xl:text-2xl">{fmt(b)}{suffix && <span className="text-sm">{suffix.trim()}</span>}</span>
      </div>
      <div className="mt-1 text-xs"><Delta a={a} b={b} digits={digits} neutral={neutral} suffix={suffix} /></div>
    </Card>
  );
}

function CountCard({ kind, tone, icon, value, onClick }: {
  kind: CompareKind; tone: "ok" | "bad" | "neutral"; icon: ReactNode; value: number; onClick?: () => void;
}) {
  const { t, locale } = useI18n();
  const tones = { ok: "text-ok bg-ok/10", bad: "text-bad bg-bad/10", neutral: "text-fg-2 bg-panel-2" };
  return (
    <Card onClick={onClick} role={onClick ? "button" : undefined} tabIndex={onClick ? 0 : undefined}
      onKeyDown={onClick ? (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onClick(); } } : undefined}
      className={cn("p-4 transition", onClick && "cursor-pointer hover:border-accent/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50")}>
      <div className="flex items-center justify-between">
        <span className="label">{t(`insights.compare.kind.${kind}` as TKey)}</span>
        <span className={cn("rounded-lg p-1.5", tones[tone])}>{icon}</span>
      </div>
      <div className={cn("mt-3 font-display text-3xl font-semibold tracking-tight tabular-nums", value && tone === "bad" && "text-bad", value && tone === "ok" && "text-ok")}>
        {fmtNumber(value, locale)}
      </div>
      {onClick && <div className="mt-1 text-2xs text-fg-3">{t("insights.compare.seeResources")}</div>}
    </Card>
  );
}

function AccountsTable({ accounts, mode, span, onDrill }: {
  accounts: CompareAccount[]; mode: Mode; span: Span; onDrill: (d: DrillState) => void;
}) {
  const { t, locale } = useI18n();
  const [open, setOpen] = useState<string | null>(accounts.length === 1 ? accounts[0].id : null);
  return (
    <Card className="mt-5 overflow-hidden">
      <div className="border-b border-line px-4 py-3">
        <h3 className="text-sm font-semibold">{t("insights.compare.byAccount")}</h3>
        <p className="text-2xs text-fg-3">{t("insights.compare.byAccountHint")}</p>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="border-b border-line bg-panel-2/40">
            <tr>
              <Th>{t("insights.compare.account")}</Th><Th>{t("insights.compare.score")}</Th><Th>{t("insights.compare.resources")}</Th>
              {COLUMNS.map((col) => <Th key={col.kind}>{t(`insights.compare.kind.${col.kind}` as TKey)}</Th>)}
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {accounts.map((a) => {
              const c = mode === "net" ? a.net : a.flow;
              const isOpen = open === a.id;
              return (
                <Fragment key={a.id}>
                  <tr className={cn("cursor-pointer hover:bg-panel-2/40", a.not_rescanned && "opacity-60")} onClick={() => setOpen(isOpen ? null : a.id)} aria-expanded={isOpen}>
                    <td className="min-w-[22rem] px-4 py-3">
                      <span className="flex items-center gap-2 font-medium">
                        <ChevronRight className={cn("h-4 w-4 text-fg-3 transition", isOpen && "rotate-90")} />{a.name}
                        {a.not_rescanned && <Badge tone="neutral">{t("insights.compare.notRescanned")}</Badge>}
                      </span>
                      {a.scan_a && a.scan_b && (
                        <span className="ml-6 block text-2xs font-normal text-fg-3">
                          {t("insights.compare.scansUsed", { a: fmtDate(a.scan_a.started_at, locale), b: fmtDate(a.scan_b.started_at, locale) })}
                        </span>
                      )}
                      {a.cascade && !a.not_rescanned && <AccountPhrase account={a} cascade={a.cascade} onDrill={onDrill} />}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 font-mono text-xs"><SnapPair a={a.a} b={a.b} field="score" digits={1} /></td>
                    <td className="whitespace-nowrap px-4 py-3 font-mono text-xs"><SnapPair a={a.a} b={a.b} field="total" neutral /></td>
                    {COLUMNS.map((col) => (
                      <td key={col.kind} className="px-4 py-3">
                        <CountCell value={c[col.kind]} tone={col.tone}
                          onClick={() => onDrill({ kind: col.kind, account_id: a.id, account: a.name })} />
                      </td>
                    ))}
                  </tr>
                  {isOpen && (
                    <tr>
                      <td colSpan={3 + COLUMNS.length} className="bg-panel-2/20 px-4 py-4">
                        <AccountBreakdown account={a} span={span} mode={mode} onDrill={onDrill} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function SnapPair({ a, b, field, digits = 0, neutral = false }: {
  a: CompareSnapshot; b: CompareSnapshot; field: "score" | "total"; digits?: number; neutral?: boolean;
}) {
  const { locale } = useI18n();
  const fmt = (v: number | null) => (v === null ? "—" : fmtNumber(v, locale, digits));
  return (
    <span className="inline-flex items-center gap-1.5">
      <span className="text-fg-3">{fmt(a[field])}</span><ArrowRight className="h-3 w-3 text-fg-3" /><span>{fmt(b[field])}</span>
      <Delta a={a[field]} b={b[field]} digits={digits} neutral={neutral} />
    </span>
  );
}

function CountCell({ value, tone, onClick }: { value: number; tone: "ok" | "bad" | "neutral"; onClick: () => void }) {
  const { locale } = useI18n();
  if (!value) return <span className="font-mono text-xs text-fg-3">0</span>;
  return (
    <button type="button" onClick={(e) => { e.stopPropagation(); onClick(); }}
      className={cn("rounded-md px-2 py-0.5 font-mono text-xs font-semibold transition hover:ring-1 hover:ring-accent/40",
        tone === "bad" ? "bg-bad/10 text-bad" : tone === "ok" ? "bg-ok/10 text-ok" : "bg-panel-2 text-fg")}>
      {fmtNumber(value, locale)}
    </button>
  );
}

function AccountBreakdown({ account, span, mode, onDrill }: {
  account: CompareAccount; span: Span; mode: Mode; onDrill: (d: DrillState) => void;
}) {
  const { t, locale } = useI18n();
  const [hideRotation, setHideRotation] = useState(true);
  const q = useQuery({ queryKey: ["scans", "compare", span.w, account.id], queryFn: () => api.scans.compare(span.w, account.id) });
  if (q.isError) return <ErrorState error={q.error} />;
  if (q.isPending) return <LoadingBlock rows={3} />;
  const b = q.data.breakdown;
  if (!b) return null;
  const rotation = b.by_type.filter((x) => x.rotation);
  const types = hideRotation ? b.by_type.filter((x) => !x.rotation) : b.by_type;
  const dims = b.by_dimension;
  return (
    <div className="grid gap-5 lg:grid-cols-[3fr_2fr]">
      <div>
        <div className="mb-2 flex items-center justify-between gap-3">
          <span className="label">{t("insights.compare.byType")}</span>
          {rotation.length > 0 && (
            <Toggle checked={hideRotation} onChange={setHideRotation}
              label={<span className="text-xs">{t("insights.compare.hideRotation", { n: fmtNumber(rotation.reduce((s, x) => s + x.discovered + x.deleted, 0), locale) })}</span>} />
          )}
        </div>
        {types.length === 0 ? <p className="text-xs text-fg-3">{t("insights.compare.noChange")}</p> : (
          <ul className="divide-y divide-line rounded-lg border border-line bg-panel">
            {types.map((x) => (
              <li key={x.resource_type} className="flex flex-wrap items-center gap-2 px-3 py-2">
                <span className="min-w-0 flex-1 truncate font-mono text-xs">{x.resource_type}</span>
                {x.rotation && <Badge tone="neutral"><Repeat2 className="mr-1 inline h-3 w-3" />{t("insights.compare.rotation")}</Badge>}
                {COLUMNS.filter((col) => (x as CompareCounts)[col.kind]).map((col) => (
                  <button key={col.kind} type="button" title={t(`insights.compare.kind.${col.kind}` as TKey)}
                    onClick={() => onDrill({ kind: col.kind, account_id: account.id, account: account.name, resource_type: x.resource_type })}
                    className={cn("inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 font-mono text-2xs transition hover:ring-1 hover:ring-accent/40",
                      col.tone === "bad" ? "bg-bad/10 text-bad" : col.tone === "ok" ? "bg-ok/10 text-ok" : "bg-panel-2 text-fg-2")}>
                    {col.icon}{fmtNumber((x as CompareCounts)[col.kind], locale)}
                  </button>
                ))}
              </li>
            ))}
          </ul>
        )}
      </div>
      <div>
        <span className="label mb-2 block">{t("insights.compare.byDimension")}</span>
        {dims.length === 0 ? <p className="text-xs text-fg-3">{t("insights.compare.noDimension")}</p> : (
          <BarList tone={dims.some((x) => x.regression) ? "bad" : "accent"}
            items={dims.map((x) => ({
              key: x.key, value: x.regression + x.resolved + x.discovered, label: <span className="font-mono text-xs">{x.key}</span>,
              sub: [
                x.regression ? t("insights.compare.dimRegression", { n: x.regression }) : null,
                x.resolved ? t("insights.compare.dimResolved", { n: x.resolved }) : null,
                x.discovered ? t("insights.compare.dimDiscovered", { n: x.discovered }) : null,
              ].filter(Boolean).join(" · "),
            }))}
            onClick={(key) => {
              const x = dims.find((y) => y.key === key)!;
              onDrill({ kind: x.regression ? "regression" : x.resolved ? "fixed" : "discovered", account_id: account.id, account: account.name, dimension: key });
            }} />
        )}
        <p className="mt-2 text-2xs text-fg-3">{t(mode === "net" ? "insights.compare.netHint" : "insights.compare.flowHint")}</p>
      </div>
    </div>
  );
}

const PAGE = 50;

function DrillDrawer({ drill, span, mode, onClose }: { drill: DrillState; span: Span; mode: Mode; onClose: () => void }) {
  const { t, locale } = useI18n();
  const navigate = useNavigate();
  const [kind, setKind] = useState<CompareDrillKind>(drill.kind);
  const [actor, setActor] = useState<string | undefined>();
  const flow = drill.flow || mode === "flow";
  const q = useInfiniteQuery({
    queryKey: ["scans", "compare", "items", span.w, flow, drill, kind, actor],
    queryFn: ({ pageParam }) => api.scans.compareItems({
      ...span.w, kind, net: !flow, account_id: drill.account_id, actor,
      resource_type: drill.resource_type, dimension: drill.dimension, offset: pageParam, limit: PAGE,
    }),
    initialPageParam: 0,
    placeholderData: keepPreviousData,
    getNextPageParam: (last) => (last.offset + last.items.length < last.total ? last.offset + last.items.length : undefined),
  });
  const items = q.data?.pages.flatMap((p) => p.items) ?? [];
  const total = q.data?.pages[0]?.total ?? 0;
  const actors = q.data?.pages[0]?.actors ?? [];
  const scope = [drill.account, drill.resource_type, drill.dimension].filter(Boolean).join(" · ");
  const { can } = useAuth();
  const canRevert = kind === "regression" && can("remediation:propose");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [revert, setRevert] = useState<string[] | null>(null);
  const toggle = (id: string) => setPicked((cur) => {
    const next = new Set(cur);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return next;
  });
  const chip = (active: boolean) => cn("rounded-full border px-3 py-1 text-xs transition",
    active ? "border-accent/50 bg-accent/10 text-fg" : "border-line bg-panel-2/40 text-fg-2 hover:border-accent/40 hover:text-fg");
  return (
    <Drawer open onClose={onClose} width="max-w-3xl"
      title={<span className="flex items-center gap-2">{t(`insights.compare.kind.${kind}` as TKey)}<Badge tone="neutral">{fmtNumber(total, locale)}</Badge></span>}
      subtitle={`${fmtDate(span.a, locale)} → ${fmtDate(span.b, locale)}${scope ? ` · ${scope}` : ""}`}>
      {(drill.waivers || actors.length >= 2) && (
        <div className="mb-3 flex flex-wrap items-center gap-2">
          {drill.waivers && (
            <Segmented size="sm" value={kind} onChange={(k) => { setKind(k); setActor(undefined); setPicked(new Set()); }} options={[
              { value: "waived" as CompareDrillKind, label: t("insights.compare.cascade.waived") },
              { value: "waiver_lifted" as CompareDrillKind, label: t("insights.compare.cascade.waiverLifted") },
            ]} />
          )}
          {actors.length >= 2 && (
            <>
              <button type="button" aria-pressed={!actor} className={chip(!actor)} onClick={() => { setActor(undefined); setPicked(new Set()); }}>
                {t("insights.compare.cascade.allActors")} <span className="ml-1 font-mono">{fmtNumber(q.data?.pages[0]?.actors_total ?? total, locale)}</span>
              </button>
              {actors.map((x) => {
                const value = x.actor ?? "__none__";
                return (
                  <button key={value} type="button" aria-pressed={actor === value} className={chip(actor === value)}
                    onClick={() => { setActor(value); setPicked(new Set()); }}>
                    <span className="inline-block max-w-[14rem] truncate align-bottom">{x.actor ?? t("insights.compare.cascade.unknownActor")}</span>
                    <span className="ml-1 font-mono">{fmtNumber(x.n, locale)}</span>
                  </button>
                );
              })}
            </>
          )}
        </div>
      )}
      {q.isError ? <ErrorState error={q.error} /> : q.isPending ? <LoadingBlock rows={6} /> : items.length === 0 ? (
        <EmptyState icon={<CheckCircle2 />} title={t("insights.compare.noChange")} />
      ) : (
        <>
          <ul className="divide-y divide-line">
            {items.map((r) => (
              <li key={r.event_id} className="flex items-start gap-2">
                {canRevert && (
                  <input type="checkbox" className="mt-4 accent-[rgb(var(--accent))]" checked={picked.has(r.event_id)} onChange={() => toggle(r.event_id)}
                    disabled={r.revertable === false}
                    aria-label={t("remediation.revert.select", { name: r.name })} />
                )}
                <button type="button" onClick={() => navigate(`/app/inventory?resource=${r.resource_id}`)}
                  className="flex min-w-0 flex-1 items-start gap-3 px-1 py-3 text-left hover:bg-panel-2/40">
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-2">
                      <span className="truncate text-sm font-medium">{r.name}</span>
                      {r.deleted ? <Badge tone="neutral">{t("insights.compare.gone")}</Badge> : <RestoreBadge info={r} />}
                    </span>
                    <span className="block truncate text-2xs text-fg-3">{r.resource_type} · {r.account}{r.region ? ` · ${r.region}` : ""}</span>
                    {r.dimensions.length > 0 && (
                      <span className="mt-1 flex flex-wrap gap-1.5">
                        {r.dimensions.map((x) => (
                          <span key={x.key} className="rounded bg-panel-2 px-1.5 py-0.5 font-mono text-2xs">
                            {x.key}: <span className="text-fg-3 line-through">{x.before ?? t("scanCenter.empty")}</span> → <span className={kind === "regression" ? "text-bad" : "text-ok"}>{x.after ?? t("scanCenter.empty")}</span>
                          </span>
                        ))}
                      </span>
                    )}
                    {r.dimensions.length === 0 && r.violations.length > 0 && (
                      <span className="mt-1 block font-mono text-2xs text-bad">{t("insights.compare.missing", { keys: r.violations.join(", ") })}</span>
                    )}
                  </span>
                  <span className="shrink-0 text-right text-2xs text-fg-3">
                    {r.at && <span className="block">{fmtRelative(r.at, locale)}</span>}
                    {r.actor && <span className="block max-w-[12rem] truncate">{t("scanCenter.by", { actor: r.actor })}{r.tool ? ` (${r.tool})` : ""}</span>}
                  </span>
                </button>
                {canRevert && !r.deleted && r.revertable !== false && r.restore?.state !== "restored" && (
                  <Button size="xs" variant="secondary" className="mt-3 shrink-0" icon={<History className="h-3.5 w-3.5" />} onClick={() => setRevert([r.event_id])}>
                    {t("remediation.revert.button")}
                  </Button>
                )}
              </li>
            ))}
          </ul>
          {q.hasNextPage && (
            <div className="pt-3 text-center">
              <Button size="sm" variant="secondary" loading={q.isFetchingNextPage} onClick={() => q.fetchNextPage()}>
                {t("insights.compare.more", { n: fmtNumber(total - items.length, locale) })}
              </Button>
            </div>
          )}
          {canRevert && <RevertBar count={picked.size} onClear={() => setPicked(new Set())} onRevert={() => setRevert([...picked])} />}
        </>
      )}
      {revert && <RevertModal eventIds={revert} onClose={() => setRevert(null)} onDone={() => setPicked(new Set())} />}
    </Drawer>
  );
}
