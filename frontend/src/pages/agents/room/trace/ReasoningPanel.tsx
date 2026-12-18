import { useQuery } from "@tanstack/react-query";
import { Maximize2 } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Segmented } from "../../../../components/ui/Field";
import { Modal } from "../../../../components/ui/Modal";
import { EmptyState } from "../../../../components/ui/States";
import { useI18n } from "../../../../i18n";
import { api, type RoomRun, type TraceOutcome, type TraceSummary } from "../../../../lib/api";
import { fmtCompact, fmtNumber } from "../../../../lib/format";
import { ReasoningGraph } from "../ReasoningGraph";
import { DecisionPaths } from "./DecisionPath";
import { TraceWaterfall } from "./TraceWaterfall";
import { GRAPH_OUTCOME, fmtMs } from "./traceMeta";

type View = "overview" | "trace" | "path";

function Kpis({ s }: { s: TraceSummary }) {
  const { t, locale } = useI18n();
  const items: [string, string, string?][] = [
    [t("trace.kpi.duration"), fmtMs(s.duration_ms)],
    [t("trace.kpi.tools"), fmtNumber(s.tool_calls, locale)],
    [t("trace.kpi.llm"), fmtNumber(s.llm_calls, locale), "text-accent-2"],
    [t("trace.kpi.tokens"), `${fmtCompact(s.tokens_in, locale)} → ${fmtCompact(s.tokens_out, locale)}`, "text-accent-2"],
    [t("trace.kpi.rejected"), fmtNumber(s.rejected, locale), s.rejected ? "text-warn" : ""],
    [t("trace.kpi.repairs"), fmtNumber(s.repairs, locale)],
  ];
  return (
    <dl className="grid grid-cols-3 gap-2">
      {items.map(([k, v, c]) => (
        <div key={k} className="rounded-lg border border-line bg-panel-2/40 px-2.5 py-1.5">
          <dt className="text-2xs text-fg-3">{k}</dt>
          <dd className={`font-mono text-sm font-semibold ${c ?? ""}`}>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

/** "Reasoning" tab: aggregate graph, real execution trace and per-resource decision paths of the latest run. */
export function ReasoningPanel({ run, journal }: { run: RoomRun; journal: ReactNode }) {
  const { t } = useI18n();
  const [view, setView] = useState<View>("overview");
  const [outcome, setOutcome] = useState<TraceOutcome | "">("");
  const [full, setFull] = useState(false);
  const running = run.status === "running";
  const sq = useQuery({
    queryKey: ["trace-summary", run.id],
    queryFn: () => api.agents.trace(run.id, { limit: 0 }),
    refetchInterval: running ? 3000 : false,
    meta: { silent: true },
  });
  const s = sq.data?.summary;
  const missing = <EmptyState className="py-8" title={t("trace.unavailableTitle")} description={t("trace.unavailable")} />;
  const trace = s?.available ? <TraceWaterfall runId={run.id} summary={s} running={running} /> : missing;
  const paths = s?.available ? <DecisionPaths runId={run.id} outcome={outcome} onOutcome={setOutcome} running={running} /> : missing;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Segmented size="sm" value={view} onChange={setView} options={[
          { value: "overview", label: t("trace.view.overview") },
          { value: "trace", label: t("trace.view.trace") },
          { value: "path", label: t("trace.view.path") },
        ]} />
        {s?.available && (
          <button type="button" onClick={() => setFull(true)} className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs text-fg-2 hover:bg-panel-2 hover:text-fg">
            <Maximize2 className="h-3.5 w-3.5" /> {t("trace.fullscreen")}
          </button>
        )}
      </div>
      {s?.available && <Kpis s={s} />}
      {view === "overview" && (
        <div className="space-y-6">
          <div>
            <h3 className="mb-2 text-sm font-semibold">{t("room.graph.title")}</h3>
            <ReasoningGraph run={run} onPick={s?.available ? (id) => { setOutcome(GRAPH_OUTCOME[id] ?? ""); setView("path"); } : undefined} />
            {s?.available && <p className="mt-1 text-2xs text-fg-3">{t("trace.pickHint")}</p>}
          </div>
          {journal}
        </div>
      )}
      {view === "trace" && trace}
      {view === "path" && paths}
      <Modal open={full} onClose={() => setFull(false)} size="xl" title={t("trace.title")} subtitle={s ? <Kpis s={s} /> : undefined}>
        <div className="grid gap-6 lg:grid-cols-2">
          <section><h3 className="mb-2 text-sm font-semibold">{t("trace.view.trace")}</h3>{trace}</section>
          <section><h3 className="mb-2 text-sm font-semibold">{t("trace.view.path")}</h3>{paths}</section>
        </div>
      </Modal>
    </div>
  );
}
