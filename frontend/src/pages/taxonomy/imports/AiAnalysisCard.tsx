import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowRight, Sparkles } from "lucide-react";
import { useEffect, useRef } from "react";
import { AiButton, AiDisclaimer, ConfidenceBar } from "../../../components/ai/kit";
import { Badge } from "../../../components/ui/Badge";
import { Card, CardHeader } from "../../../components/ui/Card";
import { Spinner } from "../../../components/ui/States";
import { useI18n } from "../../../i18n";
import { useAi } from "../../../lib/ai-context";
import { api, type ImportRole, type ImportStructure, type ValueImport } from "../../../lib/api";
import { fmtNumber } from "../../../lib/format";
import { errMsg } from "../../../lib/toast-context";
import { itemStatusTone } from "./importUi";

const ROLES: ImportRole[] = ["value", "label", "parent", "description", "aliases"];

/** The AI reads the raw data for the chosen dimension, explains what it understood and sets the extraction plan. */
export function AiAnalysisCard({ imp, ro }: { imp: ValueImport; ro: boolean }) {
  const { t, locale } = useI18n();
  const { enabled } = useAi();
  const qc = useQueryClient();
  const st = imp.structure as ImportStructure;
  const sensitive = imp.dimension.sensitive;
  const started = useRef(false);
  const run = useMutation({
    mutationFn: () => api.valueImports.aiAnalyze(imp.id, locale),
    onSuccess: (d) => {
      qc.setQueryData(["value-import", imp.id], d);
      qc.invalidateQueries({ queryKey: ["value-import-items", imp.id] });
    },
  });
  const { mutate } = run;
  // Analyse once, automatically, when the draft opens (the user can re-run it).
  useEffect(() => {
    if (!started.current && enabled && !sensitive && !ro && !st.ai) {
      started.current = true;
      mutate();
    }
  }, [enabled, sensitive, ro, st.ai, mutate]);

  const ai = st.ai;
  const manual = ai && JSON.stringify(ai.mapping) !== JSON.stringify(st.mapping);
  return (
    <Card className="border-accent-2/30">
      <CardHeader icon={<Sparkles className="h-4 w-4 text-accent-2" />} title={t("valueImport.aiTitle", { key: imp.dimension.key })}
        subtitle={sensitive ? t("valueImport.aiSensitive") : t("valueImport.aiHint")}
        actions={!ro && !sensitive && (
          <AiButton size="sm" loading={run.isPending} onClick={() => run.mutate()}>{ai ? t("valueImport.aiRerun") : t("valueImport.aiRun")}</AiButton>
        )} />
      <div className="space-y-4 p-5">
        {run.isPending && (
          <div className="flex items-center gap-3 rounded-xl border border-accent-2/30 bg-accent-2/5 p-4 text-sm text-fg-2" aria-live="polite">
            <Spinner /> {t("valueImport.aiRunning", { key: imp.dimension.key, rows: fmtNumber(st.row_count, locale) })}
          </div>
        )}
        {run.isError && (
          <div className="flex items-start gap-2 rounded-xl border border-warn/30 bg-warn/5 p-3 text-sm text-fg-2">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warn" /> {t("valueImport.aiFailed", { error: errMsg(run.error) })}
          </div>
        )}
        {!enabled && !sensitive && <p className="text-sm text-fg-3">{t("valueImport.aiOff")}</p>}
        {ai && !run.isPending && (
          <>
            <p className="text-sm leading-relaxed text-fg">{ai.explanation}</p>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              {ROLES.filter((r) => ai.columns[r]).map((r) => (
                <span key={r} className="inline-flex items-center gap-1 rounded-lg border border-line bg-panel-2/60 px-2 py-1">
                  <span className="text-fg-3">{t(`valueImport.role.${r}`)}</span> <ArrowRight className="h-3 w-3 text-fg-3" />
                  <span className="font-mono text-fg">{ai.columns[r]}</span>
                </span>
              ))}
              {ai.transforms.extract && <Badge className="font-mono">extract /{ai.transforms.extract}/</Badge>}
              {ai.transforms.case !== "keep" && <Badge>{ai.transforms.case}</Badge>}
              <span className="ml-auto flex w-40 items-center gap-2 text-fg-3">{t("valueImport.confidence")} <ConfidenceBar value={ai.confidence} className="flex-1" /></span>
            </div>
            {ai.warnings.map((w, i) => <p key={i} className="flex items-start gap-1.5 text-xs text-warn"><AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" /> {w}</p>)}
            {ai.previous && <p className="text-xs text-fg-3">{t("valueImport.aiPrevious")}</p>}
            {manual && <p className="text-xs text-fg-3">{t("valueImport.aiOverridden")}</p>}
          </>
        )}
        <div>
          <div className="label mb-2">{t("valueImport.extracted", { n: fmtNumber(imp.stats.total ?? 0, locale) })}</div>
          {st.sample.length ? (
            <div className="flex flex-wrap gap-1.5">
              {st.sample.map((s) => (
                <span key={s.value} title={t(`valueImport.status.${s.status}`)} className="inline-flex items-center gap-1.5 rounded-lg border border-line px-2 py-1 text-xs">
                  <span className="font-mono text-fg">{s.value}</span>
                  <Badge tone={itemStatusTone(s.status)}>{t(`valueImport.status.${s.status}`)}</Badge>
                  {s.usage > 0 && <span className="text-2xs text-fg-3">{t("valueImport.usedOn", { n: fmtNumber(s.usage, locale) })}</span>}
                </span>
              ))}
              {(imp.stats.total ?? 0) > st.sample.length && <span className="self-center text-xs text-fg-3">+{fmtNumber((imp.stats.total ?? 0) - st.sample.length, locale)}</span>}
            </div>
          ) : <p className="text-sm text-fg-3">{t("valueImport.nothingExtracted")}</p>}
        </div>
        {ai && <AiDisclaimer />}
      </div>
    </Card>
  );
}
