import { useMutation, useQuery } from "@tanstack/react-query";
import { Check, Sparkles, X } from "lucide-react";
import { useState } from "react";
import { AiButton, AiDisclaimer, ConfidenceBar } from "../../../components/ai/kit";
import { Button } from "../../../components/ui/Button";
import { Input } from "../../../components/ui/Field";
import { useI18n } from "../../../i18n";
import { api, type Dimension, type ValueDraft } from "../../../lib/api";
import { errMsg, useToast } from "../../../lib/toast-context";
import { useInvalidateReferential } from "./useDimension";

/** Banner over the value referential: AI drafts for values without description, accepted one by one or in bulk. */
export function ValueDrafts({ dim }: { dim: Dimension }) {
  const { t, locale } = useI18n();
  const toast = useToast();
  const invalidate = useInvalidateReferential();
  const all = useQuery({ queryKey: ["values-all", dim.id], queryFn: () => api.taxonomy.values(dim.id, { limit: 1000 }) });
  const [drafts, setDrafts] = useState<(ValueDraft & { edited?: string })[]>([]);
  const undescribed = (all.data?.items ?? []).filter((v) => v.is_active && !v.description.trim());
  const byValue = new Map((all.data?.items ?? []).map((v) => [v.value, v]));

  const propose = useMutation({
    mutationFn: () => api.ai.valueDescriptions(dim.id, undescribed.slice(0, 40).map((v) => v.value), locale),
    onSuccess: (r) => {
      setDrafts(r.items);
      if (!r.items.length) toast.push(t("ai.ref.noDraft"), "info");
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const accept = async (items: (ValueDraft & { edited?: string })[]) => {
    try {
      for (const d of items) {
        const row = byValue.get(d.value);
        if (row) await api.taxonomy.updateValue(row.id, { description: (d.edited ?? d.description).trim() });
      }
      setDrafts((ds) => ds.filter((d) => !items.includes(d)));
      toast.push(t("ai.ref.accepted", { n: items.length }), "ok");
      invalidate(dim.id);
    } catch (e) {
      toast.push(errMsg(e), "bad");
    }
  };

  if (dim.sensitive || (!undescribed.length && !drafts.length)) return null;
  return (
    <div className="rounded-xl border border-accent-2/30 bg-accent-2/5 p-3">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <Sparkles className="h-4 w-4 text-accent-2" />
        <span className="flex-1 text-fg-2">{t("ai.ref.undescribed", { n: undescribed.length })}</span>
        {!drafts.length && (
          <AiButton size="xs" loading={propose.isPending} onClick={() => propose.mutate()}>{t("ai.ref.proposeDescriptions")}</AiButton>
        )}
        {drafts.length > 0 && (
          <>
            <Button size="xs" variant="ai" icon={<Check className="h-3.5 w-3.5" />} disabled={!drafts.some((d) => d.confidence >= 0.85)}
              onClick={() => void accept(drafts.filter((d) => d.confidence >= 0.85))}>{t("ai.ref.acceptHigh")}</Button>
            <Button size="xs" variant="ghost" onClick={() => setDrafts([])}>{t("ai.ref.rejectAll")}</Button>
          </>
        )}
      </div>
      {drafts.length > 0 && (
        <ul className="mt-3 divide-y divide-line rounded-lg border border-line bg-panel">
          {drafts.map((d, i) => (
            <li key={d.value} className="grid items-center gap-2 px-3 py-2 md:grid-cols-[minmax(120px,1fr),3fr,auto,auto]">
              <span className="truncate font-mono text-xs font-semibold" title={d.value}>{d.value}</span>
              <div>
                <Input className="h-8 text-xs" value={d.edited ?? d.description} aria-label={d.value}
                  onChange={(e) => setDrafts((ds) => ds.map((x, j) => (j === i ? { ...x, edited: e.target.value } : x)))} />
                {d.alias_of && <p className="mt-0.5 text-2xs text-warn">{t("ai.ref.aliasOf", { value: d.alias_of })}</p>}
              </div>
              <ConfidenceBar value={d.confidence} className="w-36" />
              <div className="flex gap-1">
                <Button size="xs" variant="aiSoft" aria-label={t("ai.draft.accept")} icon={<Check className="h-3.5 w-3.5" />} onClick={() => void accept([d])} />
                <Button size="xs" variant="ghost" aria-label={t("ai.draft.reject")} icon={<X className="h-3.5 w-3.5" />}
                  onClick={() => setDrafts((ds) => ds.filter((x) => x !== d))} />
              </div>
            </li>
          ))}
        </ul>
      )}
      {drafts.length > 0 && <AiDisclaimer className="mt-2" />}
    </div>
  );
}
