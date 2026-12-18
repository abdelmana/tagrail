import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertOctagon, AlertTriangle, ArrowDownRight, ArrowUpRight, Boxes, Check, CheckCircle2, Globe2, Inbox, Loader2, Minus,
  Network, Radar, RotateCcw, Server, ShieldCheck, Tags, Trash2, XCircle,
} from "lucide-react";
import { useEffect, useId, useMemo, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { useI18n, type TFn, type TKey } from "../../i18n";
import {
  api, type LaneState, type ScanAccountProgress, type ScanActivity, type ScanCell, type ScanDetail, type ScanFeedItem,
  type ScanPhaseKey, type ScanProgressFull,
} from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { fmtDate, fmtNumber, fmtRelative } from "../../lib/format";
import { errMsg, useToast } from "../../lib/toast-context";
import { Badge } from "../ui/Badge";
import { Button } from "../ui/Button";
import { ScoreRing } from "../ui/Charts";
import { Drawer } from "../ui/Modal";
import { ErrorState, LoadingBlock } from "../ui/States";
import { ScanChanges } from "./ScanChanges";
import { fmtDuration } from "./useScanCenter";

const PHASES: ScanPhaseKey[] = ["prepare", "collect", "persist", "attribute", "finalize"];
const STALE_AFTER_S = 60;

function useNow(active: boolean, every = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const h = setInterval(() => setNow(Date.now()), every);
    return () => clearInterval(h);
  }, [active, every]);
  return now;
}

export function ProgressRing({ value, size = 148, stroke = 10, children }: { value: number; size?: number; stroke?: number; children?: ReactNode }) {
  const id = useId();
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const v = Math.min(100, Math.max(0, value));
  return (
    <div className="relative inline-flex shrink-0 items-center justify-center" style={{ width: size, height: size }}>
      <svg width={size} height={size} className="-rotate-90" aria-hidden>
        <defs>
          <linearGradient id={`${id}-g`} x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" style={{ stopColor: "rgb(var(--accent))" }} />
            <stop offset="100%" style={{ stopColor: "rgb(var(--accent-2))" }} />
          </linearGradient>
        </defs>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="rgb(var(--line))" strokeWidth={stroke} opacity={0.6} />
        <circle
          cx={size / 2} cy={size / 2} r={r} fill="none" stroke={`url(#${id}-g)`} strokeWidth={stroke} strokeLinecap="round"
          strokeDasharray={c} strokeDashoffset={c * (1 - v / 100)}
          className="motion-safe:transition-[stroke-dashoffset] motion-safe:duration-700"
          style={{ filter: "drop-shadow(0 0 8px rgb(var(--accent) / 0.45))" }}
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center text-center">{children}</div>
    </div>
  );
}

// ── Helpers ────────────────────────────────────────────────────────────────

function laneFraction(state: LaneState, pages: number, expected: number | null): number {
  if (state === "d" || state === "e") return 1;
  if (state !== "r") return 0;
  return expected ? Math.min(0.95, pages / expected) : Math.min(0.9, pages / (pages + 30));
}

function accountFraction(a: ScanAccountProgress): number {
  if (["done", "partial", "failed"].includes(a.status)) return 1;
  const parts: number[] = [];
  for (const c of a.cells) {
    parts.push(laneFraction(c[1], c[2], c[4]));
    if (c[5] !== "s") parts.push(laneFraction(c[5], c[6], c[8]));
  }
  const collect = parts.length ? parts.reduce((x, y) => x + y, 0) / parts.length : 0;
  if (a.status !== "persisting") return collect * 0.85;
  return 0.85 + 0.15 * (a.persist_total ? a.persist_done / a.persist_total : 0);
}

function activityText(t: TFn, locale: "fr" | "en", a?: ScanActivity): string {
  if (!a) return "";
  const vars = {
    account: a.account ?? "", region: a.region ?? "", page: fmtNumber(a.page ?? 0, locale),
    done: fmtNumber(a.done ?? 0, locale), total: fmtNumber(a.total ?? 0, locale),
  };
  return t(`scanCenter.activity.${a.key}` as TKey, vars);
}

const accountTone = { queued: "neutral", collecting: "accent", persisting: "violet", done: "ok", partial: "warn", failed: "bad" } as const;

// ── Entry point ────────────────────────────────────────────────────────────

export function ScanCenter({ id, onClose, onOpen }: { id: string; onClose: () => void; onOpen: (id: string) => void }) {
  const { t } = useI18n();
  return (
    <Drawer
      open
      onClose={onClose}
      width="max-w-4xl"
      title={<span className="flex items-center gap-2"><Radar className="h-5 w-5 text-accent" />{t("scanCenter.title")}</span>}
      subtitle={<span className="inline-flex items-center gap-1"><ShieldCheck className="h-3 w-3 text-ok" />{t("scanCenter.readOnly")}</span>}
    >
      {id === "new" ? <Preflight onStarted={onOpen} /> : <ScanView key={id} id={id} onOpen={onOpen} />}
    </Drawer>
  );
}

// ── Pre-flight: scope picker ───────────────────────────────────────────────

function Preflight({ onStarted }: { onStarted: (id: string) => void }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const accounts = useQuery({ queryKey: ["accounts", "scan-preflight"], queryFn: () => api.accounts.list(), enabled: can("accounts:read") });
  const active = useQuery({ queryKey: ["scans", "active"], queryFn: () => api.scans.active() });
  const enabled = useMemo(() => (accounts.data?.accounts ?? []).filter((a) => a.enabled), [accounts.data]);
  const [picked, setPicked] = useState<string[] | null>(null); // null = every enabled account
  const ids = picked ?? [];
  const est = useQuery({ queryKey: ["scans", "estimate", ids.join(",")], queryFn: () => api.scans.estimate(ids) });
  const start = useMutation({
    mutationFn: () => api.scans.start(ids),
    onSuccess: (s) => {
      qc.invalidateQueries({ queryKey: ["scans"] });
      onStarted(s.id);
    },
    onError: (e) => {
      toast.push(errMsg(e), "bad");
      void active.refetch();
    },
  });
  const isPicked = (id: string) => picked === null || picked.includes(id);
  const toggle = (id: string) => {
    const base = picked ?? enabled.map((a) => a.id);
    const next = base.includes(id) ? base.filter((x) => x !== id) : [...base, id];
    setPicked(next.length === enabled.length ? null : next);
  };
  const running = active.data?.running;

  return (
    <div className="space-y-5">
      {running && (
        <div className="flex items-center gap-3 rounded-xl border border-accent/30 bg-accent/10 p-3 text-sm">
          <Loader2 className="h-4 w-4 text-accent motion-safe:animate-spin" />
          <span className="flex-1">{t("scanCenter.busy")}</span>
          <Button size="sm" variant="secondary" onClick={() => onStarted(running.id)}>{t("scanCenter.showRunning")}</Button>
        </div>
      )}
      <section>
        <h3 className="font-display text-base font-semibold">{t("scanCenter.preflightTitle")}</h3>
        {can("accounts:read") && (
          <div className="mt-3 overflow-hidden rounded-xl border border-line">
            <div className="flex items-center justify-between border-b border-line bg-panel-2/40 px-4 py-2 text-xs">
              <label className="flex items-center gap-2 font-medium">
                <input type="checkbox" className="accent-[rgb(var(--accent))]" checked={picked === null}
                  onChange={() => setPicked(picked === null ? [] : null)} />
                {t("scanCenter.allAccounts")} ({enabled.length})
              </label>
              <span className="text-fg-3">{t("scanCenter.selected", { n: picked === null ? enabled.length : picked.length })}</span>
            </div>
            {accounts.isPending ? <div className="p-4"><LoadingBlock rows={2} /></div> : (
              <ul className="max-h-72 divide-y divide-line overflow-y-auto">
                {enabled.map((a) => (
                  <li key={a.id}>
                    <label className="flex cursor-pointer items-center gap-3 px-4 py-2.5 hover:bg-panel-2/40">
                      <input type="checkbox" className="accent-[rgb(var(--accent))]" checked={isPicked(a.id)} onChange={() => toggle(a.id)} />
                      <Server className="h-4 w-4 text-fg-3" />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium">{a.name}</span>
                        <span className="block text-2xs text-fg-3">
                          {a.aws_account_id ? `••••${a.aws_account_id.slice(-4)} · ` : ""}
                          {t("scanCenter.regionsN", { n: a.scan_regions.split(",").filter(Boolean).length || 1 })}
                          {a.last_scan_at ? ` · ${fmtRelative(a.last_scan_at, locale)}` : ""}
                        </span>
                      </span>
                      <Badge tone="neutral">{a.inventory_source === "config" ? "AWS Config" : "Tagging API"}</Badge>
                    </label>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </section>
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-line bg-panel-2/30 p-4">
        <div className="min-w-0 flex-1 text-sm">
          {est.data ? (
            <>
              <div>
                {est.data.eta_s
                  ? t("scanCenter.estimate", { accounts: est.data.accounts, regions: est.data.regions, eta: fmtDuration(est.data.eta_s) })
                  : t("scanCenter.estimateUnknown", { accounts: est.data.accounts, regions: est.data.regions })}
              </div>
              <div className="mt-1 flex items-center gap-1.5 text-xs text-fg-3">
                <Network className="h-3.5 w-3.5" />
                {est.data.with_links ? t("scanCenter.withLinks") : t("scanCenter.withoutLinks")}
              </div>
            </>
          ) : <span className="text-fg-3">…</span>}
        </div>
        <Button variant="primary" size="lg" icon={<Radar className="h-4 w-4" />} loading={start.isPending}
          disabled={!!running || (picked !== null && picked.length === 0) || est.data?.accounts === 0} onClick={() => start.mutate()}>
          {t("scanCenter.start")}
        </Button>
      </div>
    </div>
  );
}

// ── Running / finished scan ───────────────────────────────────────────────

function ScanView({ id, onOpen }: { id: string; onOpen: (id: string) => void }) {
  const { t } = useI18n();
  const live = useQuery({
    queryKey: ["scan-live", id],
    queryFn: () => api.scans.progress(id),
    refetchInterval: (q) => (!q.state.data || q.state.data.status === "running" ? 1500 : false),
    meta: { silent: true },
  });
  const running = live.data?.status === "running";
  const detail = useQuery({ queryKey: ["scan-detail", id], queryFn: () => api.scans.get(id), enabled: !!live.data && !running });
  const now = useNow(running);

  if (live.isError) return <ErrorState error={live.error} onRetry={() => live.refetch()} />;
  if (!live.data) return <LoadingBlock rows={6} />;
  const p = live.data.progress;
  const v2 = p.v === 2;

  if (running) {
    return (
      <div className="space-y-5">
        <LiveHero p={p} startedBy={live.data.triggered_by} now={now} />
        {v2 && <PhaseStepper p={p} />}
        {v2 && <KpiStrip p={p} />}
        {v2 && <Coverage p={p} />}
        {v2 && <ErrorsPanel p={p} />}
        {v2 && <Feed p={p} />}
      </div>
    );
  }
  return (
    <div className="space-y-5">
      {detail.data ? <ResultView d={detail.data} onOpen={onOpen} /> : <LoadingBlock rows={4} />}
      {v2 ? (
        <>
          <ErrorsPanel p={p} />
          <details className="group rounded-xl border border-line">
            <summary className="cursor-pointer select-none px-4 py-3 text-sm font-medium text-fg-2 hover:text-fg">{t("scanCenter.details")}</summary>
            <div className="space-y-5 border-t border-line p-4">
              <PhaseStepper p={p} />
              <Coverage p={p} />
              <Feed p={p} />
            </div>
          </details>
        </>
      ) : <p className="text-xs text-fg-3">{t("scanCenter.legacy")}</p>}
    </div>
  );
}

function LiveHero({ p, startedBy, now }: { p: ScanProgressFull; startedBy: string | null; now: number }) {
  const { t, locale } = useI18n();
  const since = p.updated_at ? Math.max(0, (now - Date.parse(p.updated_at)) / 1000) : 0;
  const elapsed = (p.elapsed_s ?? 0) + since;
  const eta = p.eta_s === null || p.eta_s === undefined ? null : Math.max(0, p.eta_s - since);
  const pct = p.percent ?? 0;
  return (
    <section className="ring-gradient relative overflow-hidden rounded-2xl bg-panel-2/30 p-5">
      <div className="flex flex-col items-center gap-5 sm:flex-row">
        <div role="progressbar" aria-label={t("scanCenter.progressLabel")} aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100}>
          <ProgressRing value={pct}>
            <div className="font-display text-4xl font-semibold tracking-tight">{Math.floor(pct)}<span className="text-lg text-fg-3">%</span></div>
            <div className="mt-0.5 max-w-[6.5rem] text-2xs leading-tight text-fg-3">{eta !== null ? t("scanCenter.eta", { t: fmtDuration(eta) }) : t("scanCenter.etaUnknown")}</div>
          </ProgressRing>
        </div>
        <div className="min-w-0 flex-1 text-center sm:text-left">
          <div className="flex items-center justify-center gap-2 sm:justify-start">
            <span className="relative flex h-2.5 w-2.5">
              <span className="absolute inline-flex h-full w-full rounded-full bg-accent opacity-60 motion-safe:animate-ping" />
              <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-accent" />
            </span>
            <h3 className="font-display text-lg font-semibold">{t("scanCenter.running")}</h3>
          </div>
          <p className="mt-2 truncate font-mono text-xs text-fg-2" aria-live="polite">{activityText(t, locale, p.activity)}</p>
          <div className="mt-3 flex flex-wrap justify-center gap-x-4 gap-y-1 text-xs text-fg-3 sm:justify-start">
            <span>{t("scanCenter.elapsed", { t: fmtDuration(elapsed) })}</span>
            {!!p.rate_items_s && <span>{t("scanCenter.rate", { n: fmtNumber(p.rate_items_s, locale) })}</span>}
            {startedBy && <span>{t("scanCenter.startedBy", { who: startedBy })}</span>}
          </div>
          {p.calibrating && eta === null && <p className="mt-2 text-2xs text-fg-3">{t("scanCenter.calibrating")}</p>}
        </div>
      </div>
      {since > STALE_AFTER_S && (
        <div className="mt-4 flex items-start gap-2 rounded-lg border border-warn/30 bg-warn/10 px-3 py-2 text-xs text-warn">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          {t("scanCenter.stale", { t: fmtDuration(since) })}
        </div>
      )}
    </section>
  );
}

function PhaseStepper({ p }: { p: ScanProgressFull }) {
  const { t, locale } = useI18n();
  const phases = p.phases;
  if (!phases) return null;
  const metric = (k: ScanPhaseKey): string => {
    const ph = phases[k];
    if (ph.status === "skipped") return t("scanCenter.phaseMetric.skipped");
    if (k === "collect") return t("scanCenter.phaseMetric.collect", { pages: fmtNumber(ph.pages ?? 0, locale), items: fmtNumber(ph.items ?? 0, locale) });
    if (k === "persist") return t("scanCenter.phaseMetric.persist", { done: ph.done ?? 0, total: ph.total ?? 0, resources: fmtNumber(ph.resources ?? 0, locale) });
    if (k === "attribute" && ph.total) return t("scanCenter.phaseMetric.attribute", { found: ph.found ?? 0, total: ph.total });
    return "";
  };
  return (
    <ol className="grid grid-cols-5 gap-2">
      {PHASES.map((k, i) => {
        const ph = phases[k];
        const st = ph.status;
        return (
          <li key={k} className="relative flex flex-col items-center text-center">
            {i > 0 && <span className={cn("absolute right-1/2 top-4 h-0.5 w-full -translate-x-4", st === "pending" ? "bg-line" : "bg-accent/50")} aria-hidden />}
            <span className={cn(
              "relative z-10 flex h-8 w-8 items-center justify-center rounded-full border text-xs font-semibold",
              st === "done" && "border-ok/40 bg-ok/15 text-ok",
              st === "running" && "border-accent/60 bg-accent/15 text-accent shadow-glow",
              st === "skipped" && "border-line bg-panel-2 text-fg-3",
              st === "pending" && "border-line bg-panel text-fg-3",
            )}>
              {st === "done" ? <Check className="h-4 w-4" /> : st === "running" ? <Loader2 className="h-4 w-4 motion-safe:animate-spin" />
                : st === "skipped" ? <Minus className="h-4 w-4" /> : i + 1}
            </span>
            <span className={cn("mt-2 text-xs font-medium", st === "pending" || st === "skipped" ? "text-fg-3" : "text-fg")}>{t(`scanCenter.phase.${k}` as TKey)}</span>
            <span className="mt-0.5 text-2xs leading-tight text-fg-3">{metric(k)}</span>
            {ph.duration_s !== undefined && st === "done" && <span className="mt-0.5 font-mono text-2xs text-fg-3">{fmtDuration(ph.duration_s)}</span>}
          </li>
        );
      })}
    </ol>
  );
}

function Tile({ icon, label, value, hint, tone }: { icon: ReactNode; label: string; value: ReactNode; hint?: ReactNode; tone?: "ok" | "warn" | "bad" | "accent" }) {
  return (
    <div className="rounded-xl border border-line bg-panel-2/30 p-3">
      <div className="flex items-center gap-1.5 text-2xs font-medium uppercase tracking-wide text-fg-3">{icon}{label}</div>
      <div className={cn("mt-1.5 font-display text-xl font-semibold tabular-nums",
        tone === "ok" && "text-ok", tone === "warn" && "text-warn", tone === "bad" && "text-bad", tone === "accent" && "text-accent")}>{value}</div>
      {hint && <div className="mt-0.5 text-2xs leading-snug text-fg-3">{hint}</div>}
    </div>
  );
}

function KpiStrip({ p }: { p: ScanProgressFull }) {
  const { t, locale } = useI18n();
  const c = p.counters;
  if (!c) return null;
  const score = c.score_provisional;
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
      <Tile icon={<Server className="h-3 w-3" />} label={t("scanCenter.kpi.accounts")} value={`${c.accounts_done}/${c.accounts_total}`}
        hint={c.accounts_failed ? t("scanCenter.kpi.failed", { n: c.accounts_failed }) : undefined} tone={c.accounts_failed ? "warn" : undefined} />
      <Tile icon={<Globe2 className="h-3 w-3" />} label={t("scanCenter.kpi.regions")} value={`${c.regions_done}/${c.regions_total}`}
        hint={c.regions_failed ? t("scanCenter.kpi.failed", { n: c.regions_failed }) : undefined} />
      <Tile icon={<Boxes className="h-3 w-3" />} label={t("scanCenter.kpi.resources")} value={fmtNumber(c.resources, locale)}
        hint={[t("scanCenter.kpi.read", { n: fmtNumber(c.items_raw, locale) }), c.excluded ? t("scanCenter.kpi.excluded", { n: fmtNumber(c.excluded, locale) }) : ""].filter(Boolean).join(" · ")} />
      <Tile icon={<ShieldCheck className="h-3 w-3" />} label={t("scanCenter.kpi.score")} value={score === null ? "—" : `${fmtNumber(score, locale, 1)}%`}
        tone={score === null ? undefined : score >= 90 ? "ok" : score >= 60 ? "warn" : "bad"} />
      <Tile icon={<AlertOctagon className="h-3 w-3" />} label={t("scanCenter.kpi.regressions")} value={fmtNumber(c.regressions, locale)} tone={c.regressions ? "bad" : undefined} />
      <Tile icon={<AlertTriangle className="h-3 w-3" />} label={t("scanCenter.kpi.errors")} value={fmtNumber(c.errors, locale)} tone={c.errors ? "warn" : undefined} />
    </div>
  );
}

// ── Coverage ───────────────────────────────────────────────────────────────

function LaneBar({ label, icon, state, pages, items, expected }: {
  label: string; icon: ReactNode; state: LaneState; pages: number; items: number; expected: number | null;
}) {
  const { t, locale } = useI18n();
  const f = laneFraction(state, pages, expected);
  const detail = state === "s" ? t("scanCenter.laneState.s")
    : [expected && state === "r" ? t("scanCenter.pagesOf", { n: pages, m: expected }) : pages ? t("scanCenter.pages", { n: pages }) : t(`scanCenter.laneState.${state}` as TKey),
      items ? t("scanCenter.items", { n: fmtNumber(items, locale) }) : ""].filter(Boolean).join(" · ");
  return (
    <div className="min-w-0">
      <div className="flex items-center justify-between gap-2 text-2xs">
        <span className="flex items-center gap-1 text-fg-2">{icon}{label}</span>
        <span className={cn("truncate", state === "e" ? "text-bad" : state === "d" ? "text-ok" : "text-fg-3")}>
          {state === "e" ? t("scanCenter.laneState.e") : detail}
        </span>
      </div>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-panel-2">
        <div
          className={cn("h-full rounded-full motion-safe:transition-[width] motion-safe:duration-700",
            state === "e" ? "bg-bad" : state === "d" ? "bg-ok" : state === "s" ? "bg-line" : "bg-gradient-to-r from-[rgb(var(--accent))] to-[rgb(var(--accent-2))]",
            state === "r" && !expected && "motion-safe:animate-pulse")}
          style={{ width: `${Math.round(f * 100)}%` }}
        />
      </div>
    </div>
  );
}

function RegionLanes({ a, regions }: { a: ScanAccountProgress; regions: string[] }) {
  const { t } = useI18n();
  return (
    <ul className="space-y-3">
      {a.cells.map((c: ScanCell) => (
        <li key={c[0]} className="grid items-center gap-x-4 gap-y-2 sm:grid-cols-[8rem_1fr_1fr]">
          <span className="font-mono text-xs">{regions[c[0]]}</span>
          <LaneBar label={t("scanCenter.lanes.tags")} icon={<Tags className="h-3 w-3" />} state={c[1]} pages={c[2]} items={c[3]} expected={c[4]} />
          <LaneBar label={t("scanCenter.lanes.links")} icon={<Network className="h-3 w-3" />} state={c[5]} pages={c[6]} items={c[7]} expected={c[8]} />
        </li>
      ))}
    </ul>
  );
}

function Coverage({ p }: { p: ScanProgressFull }) {
  const { t, locale } = useI18n();
  const accounts = p.accounts ?? [];
  const regions = p.regions ?? [];
  if (!accounts.length) return null;
  return (
    <section className="rounded-xl border border-line p-4">
      <div className="mb-3 flex items-baseline justify-between gap-2">
        <h4 className="text-sm font-semibold">{t("scanCenter.coverage")}</h4>
        <span className="text-2xs text-fg-3">{t("scanCenter.coverageHint")}</span>
      </div>
      {accounts.length === 1 ? (
        <>
          <div className="mb-3 flex items-center gap-2 text-xs">
            <Server className="h-3.5 w-3.5 text-fg-3" />
            <span className="font-medium">{accounts[0].name}</span>
            <span className="font-mono text-fg-3">{accounts[0].masked_id}</span>
            <Badge tone={accountTone[accounts[0].status]} className="ml-auto">{t(`scanCenter.accountStatus.${accounts[0].status}` as TKey)}</Badge>
          </div>
          <RegionLanes a={accounts[0]} regions={regions} />
        </>
      ) : accounts.length <= 12 ? (
        <ul className="divide-y divide-line">
          {accounts.map((a) => (
            <li key={a.id} className="grid grid-cols-[1fr_auto] items-center gap-x-4 gap-y-1 py-2.5 sm:grid-cols-[minmax(0,14rem)_1fr_auto_auto]">
              <span className="min-w-0">
                <span className="block truncate text-sm font-medium">{a.name}</span>
                <span className="block font-mono text-2xs text-fg-3">{a.masked_id}</span>
              </span>
              <div className="col-span-2 h-1.5 overflow-hidden rounded-full bg-panel-2 sm:col-span-1">
                <div className={cn("h-full rounded-full motion-safe:transition-[width] motion-safe:duration-700",
                  a.status === "failed" ? "bg-bad" : a.status === "partial" ? "bg-warn" : a.status === "done" ? "bg-ok" : "bg-gradient-to-r from-[rgb(var(--accent))] to-[rgb(var(--accent-2))]")}
                  style={{ width: `${Math.round(accountFraction(a) * 100)}%` }} />
              </div>
              <span className="font-mono text-2xs text-fg-3">
                {fmtNumber(a.resources, locale)}{a.regressions ? <span className="ml-1.5 text-bad">▲{a.regressions}</span> : null}
              </span>
              <Badge tone={accountTone[a.status]}>{t(`scanCenter.accountStatus.${a.status}` as TKey)}</Badge>
            </li>
          ))}
        </ul>
      ) : (
        <>
          <div className="grid grid-cols-[repeat(auto-fill,minmax(2.25rem,1fr))] gap-1.5">
            {accounts.map((a) => (
              <div key={a.id} title={`${a.name} ${a.masked_id} — ${t(`scanCenter.accountStatus.${a.status}` as TKey)}`}
                className={cn("relative h-9 overflow-hidden rounded-md border",
                  a.status === "failed" ? "border-bad/40 bg-bad/25" : a.status === "partial" ? "border-warn/40 bg-warn/25"
                    : a.status === "done" ? "border-ok/30 bg-ok/20" : a.status === "queued" ? "border-line bg-panel-2" : "border-accent/40 bg-accent/10")}>
                {["collecting", "persisting"].includes(a.status) && (
                  <div className="absolute inset-x-0 bottom-0 bg-accent/40 motion-safe:transition-[height]" style={{ height: `${Math.round(accountFraction(a) * 100)}%` }} />
                )}
              </div>
            ))}
          </div>
          <div className="mt-3 flex flex-wrap gap-3 text-2xs text-fg-3">
            {(["queued", "collecting", "done", "partial", "failed"] as const).map((s) => (
              <span key={s} className="flex items-center gap-1">
                <Badge tone={accountTone[s]} dot>{t(`scanCenter.accountStatus.${s}` as TKey)}</Badge>
                {accounts.filter((a) => a.status === s || (s === "collecting" && a.status === "persisting")).length}
              </span>
            ))}
          </div>
        </>
      )}
    </section>
  );
}

// ── Errors & feed ──────────────────────────────────────────────────────────

function ErrorsPanel({ p }: { p: ScanProgressFull }) {
  const { t } = useI18n();
  const errors = p.errors;
  const groups = useMemo(() => {
    const m = new Map<string, NonNullable<typeof errors>>();
    (errors ?? []).forEach((e) => m.set(e.cause, [...(m.get(e.cause) ?? []), e]));
    return [...m.entries()].sort((a, b) => b[1].length - a[1].length);
  }, [errors]);
  if (!errors?.length) return null;
  return (
    <section className="rounded-xl border border-warn/30 bg-warn/5 p-4">
      <h4 className="flex items-center gap-2 text-sm font-semibold text-warn"><AlertTriangle className="h-4 w-4" />{t("scanCenter.errorsTitle")}</h4>
      <ul className="mt-3 space-y-3">
        {groups.map(([cause, items]) => (
          <li key={cause}>
            <div className="flex items-baseline gap-2 text-sm">
              <span className="font-medium">{t(`scanCenter.cause.${cause}` as TKey)}</span>
              <span className="text-2xs text-fg-3">{t("scanCenter.errorsN", { n: items.length })}</span>
            </div>
            <p className="text-xs text-fg-2">{t(`scanCenter.causeHint.${cause}` as TKey)}</p>
            <ul className="mt-1 space-y-0.5">
              {items.slice(0, 4).map((e, i) => (
                <li key={i} className="truncate font-mono text-2xs text-fg-3" title={e.message}>
                  {e.account ?? "—"}{e.region ? ` · ${e.region}` : ""} — {e.message}
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </section>
  );
}

const levelIcon = {
  ok: <CheckCircle2 className="h-3.5 w-3.5 text-ok" />,
  bad: <XCircle className="h-3.5 w-3.5 text-bad" />,
  warn: <AlertTriangle className="h-3.5 w-3.5 text-warn" />,
  info: <span className="mx-1 h-1.5 w-1.5 rounded-full bg-accent" />,
};

function feedText(t: TFn, locale: "fr" | "en", f: ScanFeedItem): string {
  return t(`scanCenter.ev.${f.kind}` as TKey, {
    account: f.account ?? "", region: f.region ?? "", n: fmtNumber(f.n ?? 0, locale), d: fmtDuration(f.d),
    s: f.s ?? "—", cause: f.cause ? t(`scanCenter.cause.${f.cause}` as TKey) : "", resource: f.resource ?? "?",
    actor: f.actor ?? "?", tool: f.tool ?? "?",
  });
}

function Feed({ p }: { p: ScanProgressFull }) {
  const { t, locale } = useI18n();
  const feed = [...(p.feed ?? [])].reverse();
  const time = new Intl.DateTimeFormat(locale === "fr" ? "fr-FR" : "en-US", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  return (
    <section className="rounded-xl border border-line">
      <h4 className="border-b border-line px-4 py-2.5 text-sm font-semibold">{t("scanCenter.feed")}</h4>
      {feed.length === 0 ? (
        <div className="flex items-center gap-2 px-4 py-6 text-xs text-fg-3"><Inbox className="h-4 w-4" />{t("scanCenter.feedEmpty")}</div>
      ) : (
        <ol role="log" aria-live="polite" className="max-h-72 space-y-1 overflow-y-auto px-4 py-3">
          {feed.map((f) => (
            <li key={f.seq} className="motion-safe:animate-fade-up">
              <div className="flex items-start gap-2 text-xs">
                <span className="w-20 shrink-0 whitespace-nowrap font-mono text-2xs text-fg-3">{time.format(new Date(f.at))}</span>
                <span className="mt-0.5 flex w-4 shrink-0 justify-center">{levelIcon[f.level]}</span>
                <span className={cn("min-w-0 flex-1", f.level === "bad" ? "text-fg" : "text-fg-2")}>{feedText(t, locale, f)}</span>
              </div>
              {f.examples?.length ? (
                <ul className="ml-[5.5rem] mt-0.5 space-y-0.5">
                  {f.examples.map((x) => (
                    <li key={x.resource_id} className="truncate font-mono text-2xs text-fg-3">
                      {x.name} — {x.dimension}: <span className="line-through">{x.before ?? t("scanCenter.empty")}</span> → <span className="text-bad">{x.after ?? t("scanCenter.empty")}</span>
                    </li>
                  ))}
                </ul>
              ) : null}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

// ── Result ─────────────────────────────────────────────────────────────────

function Delta({ value, digits = 0, neutral = false, suffix = "" }: { value: number; digits?: number; neutral?: boolean; suffix?: string }) {
  const { locale } = useI18n();
  if (!value) return <span className="text-fg-3">=</span>;
  return (
    <span className={cn("inline-flex items-center gap-0.5", neutral ? "text-fg-2" : value > 0 ? "text-ok" : "text-bad")}>
      {value > 0 ? <ArrowUpRight className="h-3 w-3" /> : <ArrowDownRight className="h-3 w-3" />}
      {value > 0 ? "+" : ""}{fmtNumber(value, locale, digits)}{suffix}
    </span>
  );
}

function ResultView({ d, onOpen }: { d: ScanDetail; onOpen: (id: string) => void }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const navigate = useNavigate();
  const toast = useToast();
  const qc = useQueryClient();
  const prev = d.previous;
  const p = d.progress;
  const failedIds = (p.accounts ?? []).filter((a) => a.status === "failed" || a.status === "partial").map((a) => a.id);
  const duration = p.elapsed_s ?? (d.finished_at ? (Date.parse(d.finished_at) - Date.parse(d.started_at)) / 1000 : null);
  const retry = useMutation({
    mutationFn: () => api.scans.start(failedIds),
    onSuccess: (s) => {
      qc.invalidateQueries({ queryKey: ["scans"] });
      onOpen(s.id);
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const status = d.status as "success" | "partial" | "failed" | "running";
  const icon = status === "success" ? <CheckCircle2 className="h-5 w-5 text-ok" /> : status === "partial" ? <AlertTriangle className="h-5 w-5 text-warn" /> : <XCircle className="h-5 w-5 text-bad" />;

  return (
    <div className="space-y-5">
      <section className="ring-gradient flex flex-col items-center gap-5 rounded-2xl bg-panel-2/30 p-5 sm:flex-row">
        <ScoreRing value={d.total ? d.score : null} size={132} stroke={10} />
        <div className="min-w-0 flex-1 text-center sm:text-left">
          <h3 className="flex items-center justify-center gap-2 font-display text-lg font-semibold sm:justify-start">{icon}{t(`scanCenter.result.${status}` as TKey)}</h3>
          <div className="mt-2 flex flex-wrap justify-center gap-x-4 gap-y-1 text-xs text-fg-3 sm:justify-start">
            <span>{fmtDate(d.started_at, locale)}</span>
            <span>{t("scanCenter.duration", { t: fmtDuration(duration) })}</span>
            {d.triggered_by && <span>{t("scanCenter.startedBy", { who: d.triggered_by })}</span>}
          </div>
          <p className="mt-2 text-xs text-fg-2">{prev ? t("scanCenter.vsPrevious", { date: fmtDate(prev.started_at, locale) }) : t("scanCenter.noPrevious")}</p>
        </div>
      </section>

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
        <Tile icon={<ShieldCheck className="h-3 w-3" />} label={t("scanCenter.delta.score")} value={`${fmtNumber(d.score, locale, 1)}%`}
          hint={prev ? <Delta value={Math.round((d.score - prev.score) * 10) / 10} digits={1} suffix=" pt" /> : undefined} />
        <Tile icon={<Boxes className="h-3 w-3" />} label={t("scanCenter.delta.resources")} value={fmtNumber(d.total, locale)}
          hint={prev ? <Delta value={d.total - prev.total} neutral /> : undefined} />
        <Tile icon={<AlertOctagon className="h-3 w-3" />} label={t("scanCenter.delta.regressions")} value={fmtNumber(d.regressions, locale)} tone={d.regressions ? "bad" : undefined} />
        <Tile icon={<Check className="h-3 w-3" />} label={t("scanCenter.delta.fixed")} value={fmtNumber(d.fixed, locale)} tone={d.fixed ? "ok" : undefined} />
        <Tile icon={<Radar className="h-3 w-3" />} label={t("scanCenter.delta.discovered")} value={fmtNumber(d.discovered, locale)} />
        <Tile icon={<Trash2 className="h-3 w-3" />} label={t("scanCenter.delta.deleted")} value={fmtNumber(d.deleted ?? 0, locale)} />
      </div>

      <section className="rounded-xl border border-line">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2.5">
          <h4 className="text-sm font-semibold">{t("scanCenter.topRegressions")}</h4>
          <span className="flex items-center gap-2 text-2xs text-fg-3">
            {t("insights.reg.scanSummary", { new: fmtNumber(d.regressions, locale), closed: fmtNumber(d.regressions_closed ?? 0, locale), open: fmtNumber(d.regressions_open ?? 0, locale) })}
            <button type="button" className="text-accent hover:underline" onClick={() => navigate(`/app/insights?tab=regressions&scan=${d.id}`)}>
              {t("insights.reg.seeTable")}
            </button>
          </span>
        </div>
        {d.top_regressions.length === 0 ? (
          <p className="flex items-center gap-2 px-4 py-4 text-xs text-ok"><CheckCircle2 className="h-4 w-4" />{t("scanCenter.noRegressions")}</p>
        ) : (
          <ul className="divide-y divide-line">
            {d.top_regressions.map((r) => (
              <li key={r.event_id}>
                <button type="button" onClick={() => navigate(`/app/inventory?resource=${r.resource_id}`)}
                  className="flex w-full items-start gap-3 px-4 py-2.5 text-left hover:bg-panel-2/40">
                  <AlertOctagon className="mt-0.5 h-4 w-4 shrink-0 text-bad" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-medium">{r.name}</span>
                    <span className="block truncate text-2xs text-fg-3">{r.resource_type} · {r.account}</span>
                    {r.dimension && (
                      <span className="mt-0.5 block truncate font-mono text-2xs">
                        {r.dimension}: <span className="text-fg-3 line-through">{r.before ?? t("scanCenter.empty")}</span> → <span className="text-bad">{r.after ?? t("scanCenter.empty")}</span>
                      </span>
                    )}
                  </span>
                  {r.actor && <span className="max-w-[12rem] shrink-0 truncate text-2xs text-fg-3">{t("scanCenter.by", { actor: r.actor })}</span>}
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <ScanChanges d={d} />

      <div className="flex flex-wrap gap-2">
        <Button variant="primary" size="sm" icon={<Boxes className="h-4 w-4" />} onClick={() => navigate("/app/inventory")}>{t("scanCenter.ctaInventory")}</Button>
        {d.regressions > 0 && (
          <Button variant="secondary" size="sm" icon={<AlertOctagon className="h-4 w-4" />} onClick={() => navigate("/app/insights?tab=regressions")}>{t("scanCenter.ctaRegressions")}</Button>
        )}
        {failedIds.length > 0 && can("inventory:scan") && (
          <Button variant="secondary" size="sm" icon={<RotateCcw className="h-4 w-4" />} loading={retry.isPending} onClick={() => retry.mutate()}>{t("scanCenter.ctaRetry")}</Button>
        )}
        {can("inventory:scan") && (
          <Button variant="ghost" size="sm" icon={<Radar className="h-4 w-4" />} onClick={() => onOpen("new")}>{t("scanCenter.ctaNew")}</Button>
        )}
      </div>
    </div>
  );
}
