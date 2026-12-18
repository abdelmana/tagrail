import { useMutation, useQuery } from "@tanstack/react-query";
import { Database, RotateCcw } from "lucide-react";
import { AiButton } from "../../../components/ai/kit";
import { Button } from "../../../components/ui/Button";
import { Card, CardHeader } from "../../../components/ui/Card";
import { EmptyState, ErrorState, LoadingBlock } from "../../../components/ui/States";
import { useI18n } from "../../../i18n";
import { api, type Dimension, type ObservedValues } from "../../../lib/api";
import { useAuth } from "../../../lib/auth-context";
import { fmtNumber } from "../../../lib/format";
import { errMsg, useToast } from "../../../lib/toast-context";
import { TriageTable } from "./TriageTable";
import { IGNORE, useTriage } from "./triageState";
import { useInvalidateReferential } from "./useDimension";

/** Discovered values not yet in the referential: add with a description, map as variant, or ignore. */
export function ObservedTriage({ dim, observed, loading, error }: { dim: Dimension; observed?: ObservedValues; loading: boolean; error: unknown }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const invalidate = useInvalidateReferential();
  const ro = !can("taxonomy:write");
  const allowed = useQuery({ queryKey: ["values-all", dim.id], queryFn: () => api.taxonomy.values(dim.id, { limit: 1000 }) });
  const existing = allowed.data?.items ?? [];
  const unknown = (observed?.items ?? []).filter((i) => i.status === "unknown" && i.value);
  const ignoredItems = (observed?.items ?? []).filter((i) => i.status === "ignored");
  const triage = useTriage(unknown, existing.map((v) => v.value));
  const closedList = dim.value_type === "enum";

  const apply = useMutation({
    mutationFn: async () => {
      if (triage.adds.length) {
        await api.taxonomy.upsertValues(dim.id, triage.adds.map((value) => ({
          value, description: triage.descriptions[value].trim(), aliases: triage.aliasesOf(value),
        })), "merge");
      }
      for (const row of existing) {
        const vals = triage.aliasesOf(row.value);
        if (vals.length) await api.taxonomy.updateValue(row.id, { aliases: [...new Set([...row.aliases, ...vals])] });
      }
      if (triage.ignored.length) {
        await api.taxonomy.updateDimension(dim.id, { key: dim.key, ignored_values: [...new Set([...dim.ignored_values, ...triage.ignored])] });
      }
    },
    onSuccess: () => {
      toast.push(t("dimensions.triageApplied", { a: triage.adds.length, b: triage.variants.length, c: triage.ignored.length }), "ok");
      triage.reset();
      invalidate(dim.id);
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const restore = useMutation({
    mutationFn: (value: string) => api.taxonomy.updateDimension(dim.id, { key: dim.key, ignored_values: dim.ignored_values.filter((v) => v !== value) }),
    onSuccess: () => invalidate(dim.id),
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const pending = triage.adds.length + triage.variants.length + triage.ignored.length;
  const prefill = useMutation({
    mutationFn: () => api.ai.valueDescriptions(dim.id, triage.groups.slice(0, 40).map((g) => g.canonical.value), locale),
    onSuccess: (r) => {
      for (const d of r.items) {
        if (d.alias_of) triage.setAction(d.value, d.alias_of);
        else if (d.description) triage.setDescription(d.value, d.description);
      }
      toast.push(t("ai.ref.prefilled", { n: r.items.length }), r.items.length ? "ok" : "info");
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });

  const header = (
    <CardHeader
      icon={<Database className="h-4 w-4" />}
      title={t("dimensions.triageTitle", { n: unknown.length })}
      subtitle={observed ? t("taxonomy.observedSummary", { n: fmtNumber(observed.resources_with_key, locale), d: observed.distinct, keys: observed.keys_seen.map((k) => k.key).join(", ") }) : undefined}
      actions={!ro && unknown.length > 0 && (
        <div className="flex items-center gap-3">
          {triage.missing.length > 0 && <span className="text-xs text-bad">{t("dimensions.missingDescriptions", { n: triage.missing.length })}</span>}
          <Button size="sm" variant="primary" loading={apply.isPending} disabled={!pending || triage.missing.length > 0} onClick={() => apply.mutate()}>
            {t("dimensions.triageApply", { a: triage.adds.length, b: triage.variants.length, c: triage.ignored.length })}
          </Button>
        </div>
      )}
    />
  );

  if (error) return <Card id="dim-observed">{header}<ErrorState error={error} /></Card>;
  if (loading || allowed.isPending) return <Card id="dim-observed">{header}<LoadingBlock rows={5} /></Card>;
  if (!observed || observed.items.length === 0) {
    return <Card id="dim-observed">{header}<EmptyState icon={<Database />} title={t("taxonomy.observedEmpty")} description={t("taxonomy.observedEmptyText")} /></Card>;
  }

  return (
    <Card id="dim-observed" className="scroll-mt-24 overflow-hidden">
      {header}
      <div className="space-y-3 p-5">
        {unknown.length === 0 ? (
          <EmptyState className="py-6" title={t("dimensions.triageDone")} />
        ) : (
          <>
            <p className="rounded-lg bg-accent/10 px-3 py-2 text-sm text-fg-2">{t("dimensions.triageHint")}</p>
            {!ro && (
              <div className="flex flex-wrap gap-2 text-xs">
                <span className="self-center text-fg-2">{t("dimensions.setAll")}</span>
                <Button size="xs" variant="secondary" onClick={() => triage.setAll(IGNORE)}>{closedList ? t("dimensions.ignore") : t("dimensions.ignorePlain")}</Button>
                <Button size="xs" variant="ghost" onClick={triage.reset}>{t("dimensions.resetTriage")}</Button>
                {!dim.sensitive && (
                  <AiButton size="xs" className="ml-auto" loading={prefill.isPending} onClick={() => prefill.mutate()}>
                    {t("ai.ref.prefillTriage")}
                  </AiButton>
                )}
              </div>
            )}
            <TriageTable triage={triage} ro={ro} closedList={closedList} />
          </>
        )}
        {ignoredItems.length > 0 && (
          <details className="rounded-xl border border-line-strong px-4 py-3 text-sm">
            <summary className="cursor-pointer text-fg-2">{t("dimensions.ignoredList", { n: ignoredItems.length })}</summary>
            <div className="mt-3 flex flex-wrap gap-1.5">
              {ignoredItems.map((i) => (
                <span key={i.value} className="inline-flex items-center gap-1.5 rounded-md border border-line-strong px-2 py-1 font-mono text-xs">
                  {i.value} <span className="text-fg-2">{fmtNumber(i.count, locale)}</span>
                  {!ro && (
                    <button type="button" aria-label={t("dimensions.restore")} title={t("dimensions.restore")} onClick={() => restore.mutate(i.value)} className="text-accent">
                      <RotateCcw className="h-3 w-3" />
                    </button>
                  )}
                </span>
              ))}
            </div>
          </details>
        )}
      </div>
    </Card>
  );
}
