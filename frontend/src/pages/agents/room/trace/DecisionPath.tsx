import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ExternalLink, Loader2, Search, X } from "lucide-react";
import { useDeferredValue, useState } from "react";
import { Link } from "react-router-dom";
import { SourceBadge } from "../../../../components/ai/kit";
import { Badge } from "../../../../components/ui/Badge";
import { Button } from "../../../../components/ui/Button";
import { Input } from "../../../../components/ui/Field";
import { useI18n, type TKey } from "../../../../i18n";
import { api, type SuggestionSource, type TraceOutcome, type TraceSpan } from "../../../../lib/api";
import { cn } from "../../../../lib/cn";
import { fmtCompact } from "../../../../lib/format";
import { Clues, SpanDetail } from "./SpanDetail";
import { StatusIcon } from "./TraceWaterfall";
import { OUTCOMES, PHASE_COLOR, fmtMs, spanSummary, toolKey } from "./traceMeta";

function Node({ span }: { span: TraceSpan }) {
  const { t, locale } = useI18n();
  const [open, setOpen] = useState(false);
  const label = toolKey(span.name);
  const color = PHASE_COLOR[span.phase];
  return (
    <div className={cn("rounded-xl border bg-panel-2/40", span.status === "rejected" ? "border-warn/40" : span.status === "failed" ? "border-bad/40" : "border-line")}>
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} className="flex w-full items-start gap-2 px-3 py-2 text-left">
        <StatusIcon status={span.status} className="mt-0.5" />
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-baseline gap-x-2">
            <span className="text-xs font-medium text-fg">{label ? t(label) : span.name}</span>
            <span className="font-mono text-2xs" style={{ color: `rgb(var(${color}))` }}>{span.name}</span>
          </span>
          <span className="block break-words text-2xs text-fg-2">{spanSummary(span, t)}</span>
        </span>
        <span className="shrink-0 text-right font-mono text-2xs text-fg-3">
          {fmtMs(span.duration_ms)}
          {span.tokens_in + span.tokens_out > 0 && <span className="block text-accent-2">{fmtCompact(span.tokens_in + span.tokens_out, locale)} tk</span>}
        </span>
      </button>
      {open && <div className="px-3 pb-3"><SpanDetail span={span} /></div>}
    </div>
  );
}

/** Real decision path of one resource: tools in call order, the clues that fed the LLM, verdicts, proposal, AWS. */
function Path({ runId, resourceId, onBack }: { runId: string; resourceId: string; onBack: () => void }) {
  const { t } = useI18n();
  const q = useQuery({ queryKey: ["trace-path", runId, resourceId], queryFn: () => api.agents.tracePath(runId, resourceId) });
  if (q.isLoading) return <Loader2 className="h-4 w-4 animate-spin text-fg-3" />;
  const r = q.data?.resource;
  const spans = q.data?.spans ?? [];
  return (
    <div className="space-y-3">
      <div className="flex items-start gap-2">
        <button type="button" onClick={onBack} className="rounded-lg p-1 text-fg-3 hover:bg-panel-2 hover:text-fg" aria-label={t("trace.path.back")} title={t("trace.path.back")}>
          <ArrowLeft className="h-4 w-4" />
        </button>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            <span className="truncate font-medium">{r?.name ?? resourceId}</span>
            {r && <Link to={`/app/inventory?resource=${r.id}`} className="text-fg-3 hover:text-accent" aria-label={t("trace.path.openResource")} title={t("trace.path.openResource")}><ExternalLink className="h-3.5 w-3.5" /></Link>}
          </div>
          {r && <div className="text-2xs text-fg-3">{r.type} · {r.region}{r.account ? ` · ${r.account}` : ""}</div>}
        </div>
      </div>
      <ol className="relative space-y-2 border-l border-line pl-4" aria-label={t("trace.path.title")}>
        {spans.map((s) => (
          <li key={s.seq} className="relative">
            <span className="absolute -left-[21px] top-3 h-2.5 w-2.5 rounded-full border-2 border-panel" style={{ background: `rgb(var(${PHASE_COLOR[s.phase]}))` }} aria-hidden />
            {s.name === "llm.question" ? (
              <div className="space-y-2">
                <div className="rounded-xl border border-dashed border-accent-2/40 bg-accent-2/5 p-2">
                  <div className="mb-1 text-2xs font-semibold text-accent-2">{t("trace.clue.title")}</div>
                  <Clues d={s.data} />
                </div>
                <Node span={s} />
              </div>
            ) : <Node span={s} />}
          </li>
        ))}
        {!spans.length && <li className="text-xs text-fg-3">{t("trace.noSpan")}</li>}
      </ol>
    </div>
  );
}

export function DecisionPaths({ runId, outcome, onOutcome, running }: {
  runId: string; outcome: TraceOutcome | ""; onOutcome: (o: TraceOutcome | "") => void; running: boolean;
}) {
  const { t } = useI18n();
  const [search, setSearch] = useState("");
  const [limit, setLimit] = useState(100);
  const [selected, setSelected] = useState<string | null>(null);
  const q = useDeferredValue(search.trim());
  const res = useQuery({
    queryKey: ["trace-resources", runId, outcome, q, limit],
    queryFn: () => api.agents.traceResources(runId, { outcome: outcome || undefined, q: q || undefined, limit }),
    refetchInterval: running ? 4000 : false,
    placeholderData: (prev) => prev,
    meta: { silent: true },
  });
  if (selected) return <Path runId={runId} resourceId={selected} onBack={() => setSelected(null)} />;
  const counts = res.data?.counts;
  const items = res.data?.items ?? [];
  return (
    <div className="space-y-3">
      <div className="relative">
        <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-3" />
        <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder={t("trace.searchResource")} aria-label={t("trace.searchResource")} className="pl-7 text-xs" />
      </div>
      <div className="flex flex-wrap gap-1.5" role="group" aria-label={t("trace.path.filters")}>
        {OUTCOMES.map((o) => (
          <button key={o} type="button" aria-pressed={outcome === o} onClick={() => onOutcome(outcome === o ? "" : o)}
            className={cn("inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-2xs transition",
              outcome === o ? "border-accent bg-accent/15 text-accent" : "border-line-strong text-fg-2 hover:text-fg")}>
            {t(`trace.outcome.${o}` as TKey)} <span className="font-mono text-fg-3">{counts?.[o] ?? 0}</span>
            {outcome === o && <X className="h-3 w-3" aria-hidden />}
          </button>
        ))}
      </div>
      {res.isLoading ? <Loader2 className="h-4 w-4 animate-spin text-fg-3" /> : !items.length ? (
        <div className="py-6 text-center text-sm text-fg-3">
          {t("trace.path.none")}
          {(outcome || q) && <div><Button size="xs" variant="ghost" className="mt-2" onClick={() => { onOutcome(""); setSearch(""); }}>{t("trace.path.reset")}</Button></div>}
        </div>
      ) : (
        <>
          <p className="text-2xs text-fg-3">{t("trace.path.count", { n: res.data?.total ?? 0 })}</p>
          <ul className="divide-y divide-line rounded-xl border border-line">
            {items.map((i) => (
              <li key={i.resource_id}>
                <button type="button" onClick={() => setSelected(i.resource_id)} className="flex w-full items-center gap-2 px-3 py-2 text-left hover:bg-panel-2/50">
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-xs font-medium text-fg">{i.name}</span>
                    <span className="block truncate text-2xs text-fg-3">{i.type}{i.unresolved.length ? ` · ${t("trace.path.unresolved", { keys: i.unresolved.join(", ") })}` : ""}</span>
                  </span>
                  <span className="flex shrink-0 flex-wrap justify-end gap-1">
                    {i.sources.map((s) => <SourceBadge key={s} source={s as SuggestionSource} />)}
                    {!i.sources.length && <Badge>{t("trace.outcome.none")}</Badge>}
                    {i.rejected && <Badge tone="warn">{t("trace.outcome.rejected")}</Badge>}
                    {i.apply && <Badge tone={i.apply === "applied" ? "ok" : i.apply === "failed" ? "bad" : "neutral"}>{t(`trace.outcome.${i.apply}` as TKey)}</Badge>}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {(res.data?.total ?? 0) > items.length && (
            <Button size="xs" variant="ghost" onClick={() => setLimit((l) => l + 100)}>{t("trace.more", { n: (res.data?.total ?? 0) - items.length })}</Button>
          )}
        </>
      )}
    </div>
  );
}
