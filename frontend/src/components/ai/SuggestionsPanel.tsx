import { useMutation } from "@tanstack/react-query";
import { CheckCircle2, CircleDashed, Loader2, Sparkles, XCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useI18n, type TKey } from "../../i18n";
import { useAi } from "../../lib/ai-context";
import { streamSSE, api, type Resource, type Suggestion, type TokenUsage } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { errMsg, useToast } from "../../lib/toast-context";
import { Button } from "../ui/Button";
import { Input } from "../ui/Field";
import { EmptyState } from "../ui/States";
import { AiDisclaimer, ConfidenceBar, EvidenceList, SourceBadge, TokenChip } from "./kit";

type Stage = "rule" | "neighbour" | "ai";
interface StageState { status: string; count?: number; detail?: string }
interface Row extends Suggestion { checked: boolean; edited: string | null }

/** Drawer tab: streamed 3-stage suggestions for one resource, reviewed then turned into a pending proposal. */
export function SuggestionsPanel({ resource, onCreated }: { resource: Resource; onCreated: () => void }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const { enabled } = useAi();
  const toast = useToast();
  const [rows, setRows] = useState<Row[]>([]);
  const [stages, setStages] = useState<Partial<Record<Stage, StageState>>>({});
  const [running, setRunning] = useState(false);
  const [finished, setFinished] = useState<{ usage: TokenUsage; saved: number; unresolved: string[] } | null>(null);
  const ctrl = useRef<AbortController | null>(null);
  const expected = Object.fromEntries(resource.violations.map((v) => [v.key, v.expected ?? []]));

  useEffect(() => () => ctrl.current?.abort(), []);

  const run = async () => {
    ctrl.current?.abort();
    const c = new AbortController();
    ctrl.current = c;
    setRows([]);
    setStages({});
    setFinished(null);
    setRunning(true);
    try {
      await streamSSE("POST", `/api/ai/resources/${resource.id}/suggest`, (event, data) => {
        if (event === "suggestion") {
          const s = data as Suggestion;
          setRows((r) => [...r.filter((x) => !(x.key === s.key && x.op === s.op)),
            { ...s, checked: s.op === "remove" || s.confidence >= 0.85, edited: null }]);
        } else if (event === "stage") {
          const d = data as StageState & { stage: Stage };
          setStages((st) => ({ ...st, [d.stage]: d }));
        } else if (event === "done") setFinished(data as { usage: TokenUsage; saved: number; unresolved: string[] });
        else if (event === "error") toast.push((data as { detail: string }).detail, "bad");
      }, { query: { use_ai: enabled, lang: locale }, signal: c.signal });
    } catch (e) {
      if (!c.signal.aborted) toast.push(errMsg(e), "bad");
    } finally {
      setRunning(false);
    }
  };

  const chosen = rows.filter((r) => r.checked && (r.op === "remove" || (r.edited ?? r.value ?? "").trim()));
  const create = useMutation({
    mutationFn: () => api.ai.createProposal(resource.id, chosen.map((r) => ({
      key: r.key, op: r.op, value: r.op === "remove" ? null : (r.edited ?? r.value ?? "").trim(),
      source: r.edited !== null && r.edited !== r.value ? "manual" : r.source, kind: r.kind,
      confidence: r.edited !== null && r.edited !== r.value ? 1 : r.confidence, evidence: r.evidence,
    }))),
    onSuccess: () => {
      toast.push(t("ai.suggest.created", { n: chosen.length }), "ok");
      onCreated();
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });

  const stageIcon = (s?: StageState) => !s ? <CircleDashed className="h-3.5 w-3.5 text-fg-3" />
    : s.status === "running" ? <Loader2 className="h-3.5 w-3.5 animate-spin text-accent-2" />
    : s.status === "done" ? <CheckCircle2 className="h-3.5 w-3.5 text-ok" />
    : s.status === "error" || s.status === "unavailable" ? <XCircle className="h-3.5 w-3.5 text-bad" />
    : <CircleDashed className="h-3.5 w-3.5 text-fg-3" />;

  if (resource.compliant) return <EmptyState icon={<CheckCircle2 />} title={t("ai.suggest.compliant")} />;

  const started = running || finished || rows.length > 0;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="ai" icon={<Sparkles className="h-4 w-4" />} loading={running} onClick={() => void run()}>
          {started ? t("ai.suggest.rerun") : t("ai.suggest.run")}
        </Button>
        {!enabled && <span className="text-2xs text-fg-3">{t("ai.suggest.localOnly")}</span>}
      </div>

      {started && (
        <ol className="flex flex-wrap items-center gap-4 text-xs text-fg-2">
          {(["rule", "neighbour", "ai"] as Stage[]).map((s) => (
            <li key={s} className="inline-flex items-center gap-1.5" title={stages[s]?.detail}>
              {stageIcon(stages[s])}
              <span>{t(`ai.source.${s}` as TKey)}</span>
              {stages[s]?.count !== undefined && <span className="font-mono text-fg-3">({stages[s]?.count})</span>}
              {s === "ai" && stages.ai && !["running", "done"].includes(stages.ai.status) && (
                <span className="text-2xs text-fg-3">· {t(`ai.suggest.stage.${stages.ai.status}` as TKey)}</span>
              )}
            </li>
          ))}
        </ol>
      )}
      {stages.ai?.detail && stages.ai.status !== "done" && <p className="text-2xs text-bad">{stages.ai.detail}</p>}

      {rows.length > 0 && (
        <ul className="space-y-2">
          {rows.map((r, i) => (
            <li key={`${r.op}-${r.key}`} className={cn("rounded-xl border p-3", r.source === "ai" ? "border-accent-2/30 bg-accent-2/5" : "border-line bg-panel-2/40")}>
              <div className="flex flex-wrap items-center gap-2">
                <input type="checkbox" className="accent-[rgb(var(--accent-2))]" checked={r.checked} aria-label={r.key}
                  onChange={(e) => setRows((rs) => rs.map((x, j) => (j === i ? { ...x, checked: e.target.checked } : x)))} />
                <span className="font-mono text-xs font-semibold">{r.key}</span>
                <SourceBadge source={r.edited !== null && r.edited !== r.value ? "manual" : r.source} />
                <ConfidenceBar value={r.confidence} className="ml-auto w-40" />
              </div>
              <div className="mt-2 flex flex-wrap items-center gap-2 font-mono text-xs">
                <span className="text-fg-3 line-through">{r.current ?? "—"}</span>
                <span className="text-fg-3">→</span>
                {r.op === "remove" ? (
                  <span className="text-bad">{t("ai.suggest.removeKey")}</span>
                ) : (
                  <>
                    <Input className="h-8 max-w-xs font-mono text-xs text-accent-2" list={`sugg-${r.key}`} value={r.edited ?? r.value ?? ""}
                      aria-label={t("ai.suggest.value", { key: r.key })}
                      onChange={(e) => setRows((rs) => rs.map((x, j) => (j === i ? { ...x, edited: e.target.value, checked: true } : x)))} />
                    <datalist id={`sugg-${r.key}`}>{(expected[r.key] ?? []).map((v) => <option key={v} value={v} />)}</datalist>
                  </>
                )}
              </div>
              <EvidenceList evidence={r.evidence} />
              {r.reason && r.source === "rule" && <p className="mt-1 text-2xs text-fg-3">{r.reason}</p>}
            </li>
          ))}
        </ul>
      )}

      {finished && rows.length === 0 && (
        <EmptyState className="py-6" icon={<CircleDashed />} title={t("ai.suggest.none")} description={t("ai.suggest.noneText")} />
      )}
      {finished && finished.unresolved.length > 0 && rows.length > 0 && (
        <p className="text-2xs text-fg-3">{t("ai.suggest.unresolved", { keys: finished.unresolved.join(", ") })}</p>
      )}

      {(rows.length > 0 || finished) && (
        <div className="flex flex-wrap items-center gap-3 border-t border-line pt-3">
          {finished && <TokenChip usage={finished.usage} saved={finished.saved} />}
          <div className="ml-auto flex gap-2">
            <Button size="sm" variant="ghost" onClick={() => { setRows([]); setFinished(null); setStages({}); }}>{t("ai.suggest.dismiss")}</Button>
            {can("remediation:propose") && (
              <Button size="sm" variant="ai" disabled={!chosen.length || running} loading={create.isPending} onClick={() => create.mutate()}>
                {t("ai.suggest.create", { n: chosen.length })}
              </Button>
            )}
          </div>
        </div>
      )}
      {started && <AiDisclaimer />}
    </div>
  );
}
