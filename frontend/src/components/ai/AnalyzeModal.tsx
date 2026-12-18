import { useMutation, useQuery } from "@tanstack/react-query";
import { Sparkles } from "lucide-react";
import { useState } from "react";
import { useI18n } from "../../i18n";
import { useAi } from "../../lib/ai-context";
import { api, type JobScope } from "../../lib/api";
import { fmtCompact, fmtNumber } from "../../lib/format";
import { errMsg, useToast } from "../../lib/toast-context";
import { Badge } from "../ui/Badge";
import { Button } from "../ui/Button";
import { Field, Input, Toggle } from "../ui/Field";
import { Modal } from "../ui/Modal";
import { LoadingBlock } from "../ui/States";
import { AiDisclaimer } from "./kit";

/** Confirm scope + cost estimate, then start a background AI analysis job. */
export function AnalyzeModal({ open, onClose, scope, chips }: {
  open: boolean;
  onClose: () => void;
  scope: Pick<JobScope, "resource_ids" | "filter">;
  chips?: string[];
}) {
  const { t, locale } = useI18n();
  const toast = useToast();
  const { enabled, trackJob } = useAi();
  const [aiChoice, setUseAiStage] = useState<boolean | null>(null);
  const useAiStage = aiChoice ?? enabled;
  const [budget, setBudget] = useState<number | null>(null);
  const est = useQuery({
    queryKey: ["ai-estimate", scope],
    queryFn: () => api.ai.estimate({ ...scope, use_ai: true, lang: locale }),
    enabled: open,
    staleTime: 60_000,
  });
  const e = est.data;
  const effectiveBudget = budget ?? Math.min(e?.job_token_budget ?? 0, e?.remaining_today ?? 0);
  const start = useMutation({
    mutationFn: () => api.ai.startJob({ ...scope, use_ai: useAiStage && enabled, token_budget: useAiStage ? effectiveBudget || undefined : undefined, lang: locale }),
    onSuccess: (job) => {
      trackJob(job);
      toast.push(t("ai.analyze.started", { n: fmtNumber(job.total, locale) }), "ok");
      onClose();
    },
    onError: (err) => toast.push(errMsg(err), "bad"),
  });

  return (
    <Modal
      open={open}
      onClose={onClose}
      size="md"
      title={<span className="inline-flex items-center gap-2"><Sparkles className="h-4 w-4 text-accent-2" /> {t("ai.analyze.title")}</span>}
      subtitle={t("ai.analyze.subtitle")}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="ai" icon={<Sparkles className="h-4 w-4" />} loading={start.isPending} disabled={!e?.resources} onClick={() => start.mutate()}>
            {t("ai.analyze.launch")}
          </Button>
        </>
      }
    >
      {est.isPending ? <LoadingBlock rows={3} /> : !e ? null : (
        <div className="space-y-5 text-sm">
          <div>
            <div className="label mb-1.5">{t("ai.analyze.scope")}</div>
            <div className="flex flex-wrap gap-1.5">
              <Badge tone="violet">{t("ai.analyze.resources", { n: fmtNumber(e.resources, locale) })}</Badge>
              {(chips ?? []).map((c) => <Badge key={c}>{c}</Badge>)}
            </div>
          </div>
          <div className="grid gap-2 sm:grid-cols-3">
            <div className="rounded-xl border border-line bg-panel-2/40 p-3">
              <div className="text-2xs text-fg-3">{t("ai.analyze.local")}</div>
              <div className="font-mono text-lg font-semibold">~{fmtNumber(e.local_keys, locale)}</div>
              <div className="text-2xs text-fg-3">{t("ai.analyze.localHint")}</div>
            </div>
            <div className="rounded-xl border border-accent-2/30 bg-accent-2/5 p-3">
              <div className="text-2xs text-fg-3">{t("ai.analyze.llm")}</div>
              <div className="font-mono text-lg font-semibold">~{fmtNumber(e.ai_resources, locale)}</div>
              <div className="text-2xs text-fg-3">{t("ai.analyze.llmHint", { n: fmtNumber(e.ai_keys, locale) })}</div>
            </div>
            <div className="rounded-xl border border-line bg-panel-2/40 p-3">
              <div className="text-2xs text-fg-3">{t("ai.analyze.cost")}</div>
              <div className="font-mono text-lg font-semibold">≈ {fmtCompact(useAiStage ? e.tokens_estimate : 0, locale)}</div>
              <div className="text-2xs text-fg-3">{t("ai.analyze.remaining", { n: fmtCompact(e.remaining_today, locale) })}</div>
            </div>
          </div>
          {e.sampled && <p className="text-2xs text-fg-3">{t("ai.analyze.sampled")}</p>}
          <Toggle checked={useAiStage && enabled} onChange={setUseAiStage} label={t("ai.analyze.useAi")}
            hint={enabled ? t("ai.analyze.useAiHint") : t("ai.notConfigured")} disabled={!enabled} />
          {useAiStage && enabled && (
            <Field label={t("ai.analyze.budget")} hint={t("ai.analyze.budgetHint")}>
              <Input type="number" min={1000} step={1000} value={effectiveBudget} onChange={(ev) => setBudget(Math.max(1000, Number(ev.target.value) || 0))} />
            </Field>
          )}
          <AiDisclaimer />
        </div>
      )}
    </Modal>
  );
}
