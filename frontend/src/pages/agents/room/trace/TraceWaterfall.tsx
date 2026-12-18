import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, CircleDashed, Loader2, Search, XCircle } from "lucide-react";
import { useDeferredValue, useState } from "react";
import { Badge } from "../../../../components/ui/Badge";
import { Button } from "../../../../components/ui/Button";
import { Input, Select } from "../../../../components/ui/Field";
import { useI18n, type TKey } from "../../../../i18n";
import { api, type SpanStatus, type TracePhaseSummary, type TraceSpan, type TraceSummary } from "../../../../lib/api";
import { cn } from "../../../../lib/cn";
import { fmtCompact, fmtNumber } from "../../../../lib/format";
import { SpanDetail } from "./SpanDetail";
import { PHASE_COLOR, fmtMs, spanSummary, toolKey } from "./traceMeta";

const PAGE = 100;

export function StatusIcon({ status, className }: { status: SpanStatus; className?: string }) {
  const { t } = useI18n();
  const c = cn("h-3.5 w-3.5 shrink-0", className);
  const label = t(`trace.status.${status}` as TKey);
  if (status === "ok") return <CheckCircle2 className={cn(c, "text-ok")} aria-label={label} />;
  if (status === "rejected") return <AlertTriangle className={cn(c, "text-warn")} aria-label={label} />;
  if (status === "failed") return <XCircle className={cn(c, "text-bad")} aria-label={label} />;
  return <CircleDashed className={cn(c, "text-fg-3")} aria-label={label} />;
}

/** Position of [at, at + duration] on the run's time axis, in %. */
function bar(span: { at: string; duration_ms: number | null }, start: number, total: number) {
  const left = Math.min(100, Math.max(0, ((new Date(span.at).getTime() - start) / total) * 100));
  const width = Math.max(0.6, Math.min(100 - left, ((span.duration_ms ?? 0) / total) * 100));
  return { left: `${left}%`, width: `${width}%` };
}

function Batch({ runId, batch }: { runId: string; batch: number }) {
  const { t } = useI18n();
  const q = useQuery({ queryKey: ["trace-batch", runId, batch], queryFn: () => api.agents.trace(runId, { batch, limit: 300 }) });
  const items = q.data?.items ?? [];
  const byRes = new Map<string, TraceSpan[]>();
  for (const s of items) if (s.resource_id) byRes.set(s.resource_id, [...(byRes.get(s.resource_id) ?? []), s]);
  if (q.isLoading) return <Loader2 className="h-4 w-4 animate-spin text-fg-3" />;
  return (
    <ul className="space-y-2">
      {[...byRes.entries()].map(([rid, spans]) => {
        const question = spans.find((s) => s.name === "llm.question");
        const verdicts = spans.filter((s) => s.phase === "validate");
        return (
          <li key={rid} className="rounded-lg border border-line p-2 text-xs">
            <div className="font-medium text-fg">{q.data?.resources?.[rid]?.name ?? rid}</div>
            <div className="mt-1 grid gap-1 sm:grid-cols-[auto_1fr]">
              <span className="text-fg-3">{t("trace.batch.question")}</span>
              <span className="font-mono">{((question?.data.keys as string[]) ?? []).join(", ") || "—"}</span>
              <span className="text-fg-3">{t("trace.batch.answer")}</span>
              <ul className="space-y-0.5">
                {verdicts.map((v) => (
                  <li key={v.seq} className="flex flex-wrap items-center gap-1.5">
                    <StatusIcon status={v.status} />
                    <span className="font-mono">{String(v.data.key)} = {String(v.data.value)}</span>
                    {typeof v.data.confidence === "number" && <span className="font-mono text-fg-3">{Math.round(v.data.confidence * 100)} %</span>}
                    {v.data.round === "repair" && <Badge tone="violet">{t("trace.detail.repair")}</Badge>}
                    {typeof v.data.reason === "string" && v.data.reason && <span className="text-fg-3">— {v.data.reason}</span>}
                  </li>
                ))}
                {!verdicts.length && <li className="text-fg-3">{t("trace.detail.noAnswer")}</li>}
              </ul>
            </div>
          </li>
        );
      })}
    </ul>
  );
}

function SpanRow({ span, name, runId, start, total }: { span: TraceSpan; name?: string; runId: string; start: number; total: number }) {
  const { t, locale } = useI18n();
  const [open, setOpen] = useState(false);
  const [batch, setBatch] = useState(false);
  const label = toolKey(span.name);
  return (
    <li className="border-b border-line/60 last:border-0">
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open}
        className="grid w-full grid-cols-[14px_minmax(0,1fr)_64px] items-center gap-2 px-2 py-1.5 text-left text-xs hover:bg-panel-2/60">
        <StatusIcon status={span.status} />
        <span className="min-w-0">
          <span className="flex items-baseline gap-1.5">
            <span className="shrink-0 font-mono text-fg">{span.name}</span>
            <span className="truncate text-fg-2">{name ?? (span.batch ? t("trace.batch.label", { n: span.batch }) : "")}</span>
          </span>
          <span className="block truncate text-2xs text-fg-3" title={label ? t(label) : undefined}>{spanSummary(span, t)}</span>
          <span className="relative mt-1 block h-1 rounded-full bg-line/50" aria-hidden>
            <span className="absolute inset-y-0 rounded-full" style={{ ...bar(span, start, total), background: `rgb(var(${PHASE_COLOR[span.phase]}))` }} />
          </span>
        </span>
        <span className="text-right font-mono text-2xs text-fg-3">
          {fmtMs(span.duration_ms)}
          {span.tokens_in + span.tokens_out > 0 && <span className="block text-accent-2">{fmtCompact(span.tokens_in + span.tokens_out, locale)} tk</span>}
        </span>
      </button>
      {open && (
        <div className="space-y-2 px-2 pb-2 pl-6">
          {label && <p className="text-2xs text-fg-3">{t(label)}</p>}
          <SpanDetail span={span} />
          {span.name === "bedrock.converse" && span.batch != null && (
            <div>
              <Button size="xs" variant="ghost" onClick={() => setBatch((b) => !b)} aria-expanded={batch}>
                {batch ? t("trace.batch.close") : t("trace.batch.open")}
              </Button>
              {batch && <div className="mt-2"><Batch runId={runId} batch={span.batch} /></div>}
            </div>
          )}
        </div>
      )}
    </li>
  );
}

function PhaseSpans({ runId, phase, status, q, start, total, running }: {
  runId: string; phase: string; status: string; q: string; start: number; total: number; running: boolean;
}) {
  const { t } = useI18n();
  const [limit, setLimit] = useState(PAGE);
  const res = useQuery({
    queryKey: ["trace-spans", runId, phase, status, q, limit],
    queryFn: () => api.agents.trace(runId, { phase, status: status || undefined, q: q || undefined, limit }),
    refetchInterval: running ? 3000 : false,
    placeholderData: (prev) => prev,
    meta: { silent: true },
  });
  const items = res.data?.items ?? [];
  if (res.isLoading) return <div className="p-3"><Loader2 className="h-4 w-4 animate-spin text-fg-3" /></div>;
  if (!items.length) return <p className="p-3 text-xs text-fg-3">{t("trace.noSpan")}</p>;
  return (
    <div>
      <ol className="max-h-[420px] overflow-y-auto">
        {items.map((s) => <SpanRow key={s.seq} span={s} name={s.resource_id ? res.data?.resources?.[s.resource_id]?.name : undefined}
          runId={runId} start={start} total={total} />)}
      </ol>
      {(res.data?.total ?? 0) > items.length && (
        <Button size="xs" variant="ghost" className="m-2" onClick={() => setLimit((l) => l + PAGE)}>
          {t("trace.more", { n: (res.data?.total ?? 0) - items.length })}
        </Button>
      )}
    </div>
  );
}

function PhaseRow({ p, runId, status, q, start, total, running }: {
  p: TracePhaseSummary; runId: string; status: string; q: string; start: number; total: number; running: boolean;
}) {
  const { t, locale } = useI18n();
  const [open, setOpen] = useState(false);
  const span = new Date(p.end).getTime() - new Date(p.start).getTime();
  return (
    <li className="rounded-xl border border-line">
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open}
        className="grid w-full grid-cols-[16px_minmax(0,1fr)_auto] items-center gap-2 px-3 py-2 text-left hover:bg-panel-2/50">
        {open ? <ChevronDown className="h-4 w-4 text-fg-3" /> : <ChevronRight className="h-4 w-4 text-fg-3" />}
        <span className="min-w-0">
          <span className="flex flex-wrap items-center gap-x-2 text-sm">
            <span className="h-2 w-2 rounded-full" style={{ background: `rgb(var(${PHASE_COLOR[p.phase]}))` }} aria-hidden />
            <span className="font-medium">{t(`trace.phase.${p.phase}` as TKey)}</span>
            <span className="text-2xs text-fg-3">{t("trace.spans", { n: fmtNumber(p.count, locale) })}</span>
            {(["rejected", "failed", "skipped"] as const).map((s) => p.statuses[s] ? (
              <span key={s} className="inline-flex items-center gap-0.5 text-2xs"><StatusIcon status={s} className="h-3 w-3" />{p.statuses[s]}</span>
            ) : null)}
          </span>
          <span className="relative mt-1.5 block h-1.5 rounded-full bg-line/50" aria-hidden>
            <span className="absolute inset-y-0 rounded-full" style={{ ...bar({ at: p.start, duration_ms: span }, start, total), background: `rgb(var(${PHASE_COLOR[p.phase]}))` }} />
          </span>
        </span>
        <span className="text-right font-mono text-2xs text-fg-3">
          {fmtMs(span)}
          {p.tokens > 0 && <span className="block text-accent-2">{fmtCompact(p.tokens, locale)} tk</span>}
        </span>
      </button>
      {open && <div className="border-t border-line"><PhaseSpans runId={runId} phase={p.phase} status={status} q={q} start={start} total={total} running={running} /></div>}
    </li>
  );
}

/** Waterfall of the real execution: one collapsible row per phase, spans on the run's common time axis. */
export function TraceWaterfall({ runId, summary, running }: { runId: string; summary: TraceSummary; running: boolean }) {
  const { t } = useI18n();
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim());
  const start = new Date(summary.start).getTime();
  const total = Math.max(1, new Date(summary.end).getTime() - start);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-[160px] flex-1">
          <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-3" />
          <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder={t("trace.searchResource")} aria-label={t("trace.searchResource")} className="pl-7 text-xs" />
        </div>
        <Select value={status} onChange={(e) => setStatus(e.target.value)} aria-label={t("trace.filterStatus")} className="w-auto text-xs">
          <option value="">{t("trace.allStatuses")}</option>
          {(["ok", "rejected", "failed", "skipped", "none"] as const).map((s) => <option key={s} value={s}>{t(`trace.status.${s}` as TKey)}</option>)}
        </Select>
      </div>
      <ol className="space-y-2">
        {summary.phases.map((p) => <PhaseRow key={p.phase} p={p} runId={runId} status={status} q={q} start={start} total={total} running={running} />)}
      </ol>
    </div>
  );
}
