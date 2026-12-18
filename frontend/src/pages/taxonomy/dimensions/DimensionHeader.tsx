import { CheckCircle2, Circle, Copy, ListPlus, Settings2, Trash2, Zap } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { useMutation } from "@tanstack/react-query";
import { AiDraft } from "../../../components/ai/AiDraft";
import { Button } from "../../../components/ui/Button";
import { Card } from "../../../components/ui/Card";
import { Segmented, Toggle } from "../../../components/ui/Field";
import { InlineEdit } from "../../../components/ui/InlineEdit";
import { ConfirmButton } from "../../../components/ui/Layout";
import { useI18n, type TKey } from "../../../i18n";
import { api, type Completeness, type Dimension, type ObservedValues } from "../../../lib/api";
import { useAuth } from "../../../lib/auth-context";
import { cn } from "../../../lib/cn";
import { fmtNumber, fmtPct } from "../../../lib/format";
import { errMsg, useToast } from "../../../lib/toast-context";
import { useInvalidateReferential, useSaveDimension } from "./useDimension";

function scrollTo(id: string) {
  document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
}

export function DimensionHeader({
  dim,
  completeness,
  observed,
  onAdvanced,
  onDeleted,
}: {
  dim: Dimension;
  completeness?: Completeness;
  observed?: ObservedValues;
  onAdvanced: () => void;
  onDeleted: () => void;
}) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const ro = !can("taxonomy:write");
  const navigate = useNavigate();
  const save = useSaveDimension(dim);
  const invalidate = useInvalidateReferential();
  const impact = useMutation({
    mutationFn: () => api.taxonomy.reevaluate(true),
    onSuccess: (r) => toast.push(t("dimensions.impactResult", { before: fmtPct(r.rate_before, locale), after: fmtPct(r.rate_after, locale) }), "info"),
    onError: (e) => toast.push(errMsg(e), "bad"),
  });

  const checks: { ok: boolean; label: TKey; target: string; hint?: string }[] = [
    { ok: !!completeness?.has_description, label: "dimensions.ckDescription", target: "dim-header" },
    { ok: !!completeness?.format_defined, label: "dimensions.ckFormat", target: "dim-format" },
    {
      ok: !!completeness?.values_ok, label: "dimensions.ckValues", target: "dim-values",
      hint: completeness?.values_total ? `${completeness.values_described}/${completeness.values_total}` : undefined,
    },
    {
      ok: (completeness?.coverage_pct ?? 0) >= 95, label: "dimensions.ckCoverage", target: "dim-observed",
      hint: completeness?.coverage_pct != null ? fmtPct(completeness.coverage_pct, locale) : "—",
    },
  ];
  const keyAliases = (observed?.keys_seen ?? []).filter((k) => k.key !== dim.key);

  return (
    <Card id="dim-header" className="scroll-mt-24 p-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="font-mono text-xl font-semibold">{dim.key}</h2>
            <button type="button" className="rounded p-1 text-fg-2 hover:bg-panel-2 hover:text-fg" aria-label={t("common.copy")}
              onClick={() => { void navigator.clipboard.writeText(dim.key); toast.push(t("common.copied"), "ok"); }}>
              <Copy className="h-3.5 w-3.5" />
            </button>
            {keyAliases.map((k) => (
              <span key={k.key} className="rounded-md border border-line-strong px-2 py-0.5 font-mono text-xs text-fg-2" title={t("dimensions.keyAliasHint")}>
                {k.key} · {fmtNumber(k.count, locale)}
              </span>
            ))}
          </div>
          <div className="mt-2 text-base font-medium">
            <InlineEdit value={dim.label} disabled={ro} placeholder={t("dimensions.labelPh")} ariaLabel={t("taxonomy.label")} onSave={(v) => save.mutateAsync({ label: v })} />
          </div>
          <div className="mt-1 max-w-3xl text-sm text-fg-2">
            <InlineEdit multiline value={dim.description} disabled={ro} placeholder={t("dimensions.descriptionPh")} ariaLabel={t("taxonomy.description")} onSave={(v) => save.mutateAsync({ description: v })} />
          </div>
          {!ro && (
            <div className="mt-2 max-w-3xl">
              <AiDraft key={dim.id} path={`/api/ai/dimensions/${dim.id}/description`} query={{ lang: locale }}
                label={dim.description.trim().length < 10 ? t("ai.ref.writeDescription") : t("ai.ref.improveDescription")}
                onAccept={(text) => save.mutateAsync({ description: text })} />
            </div>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {!ro && <Button size="sm" variant="secondary" icon={<ListPlus className="h-4 w-4" />} onClick={() => navigate(`/app/taxonomy?tab=import&dim_id=${dim.id}`)}>{t("valueImport.importValues")}</Button>}
          <Button size="sm" variant="ghost" icon={<Zap className="h-4 w-4" />} loading={impact.isPending} onClick={() => impact.mutate()}>{t("dimensions.impact")}</Button>
          <Button size="sm" variant="secondary" icon={<Settings2 className="h-4 w-4" />} onClick={onAdvanced}>{t("dimensions.advanced")}</Button>
          {!ro && (
            <ConfirmButton
              size="sm"
              variant="danger"
              icon={<Trash2 className="h-4 w-4" />}
              aria-label={t("common.delete")}
              title={t("taxonomy.deleteDimension")}
              message={t("taxonomy.deleteDimensionText", { key: dim.key })}
              onConfirm={async () => {
                await api.taxonomy.deleteDimension(dim.id);
                invalidate();
                onDeleted();
              }}
            />
          )}
        </div>
      </div>

      <div className="mt-5 flex flex-wrap items-center gap-x-6 gap-y-3 border-t border-line pt-4">
        <div title={t("taxonomy.activeHint")}><Toggle disabled={ro || save.isPending} checked={dim.is_active} onChange={(v) => save.mutate({ is_active: v })} label={t("taxonomy.active")} /></div>
        <div title={t("taxonomy.requiredHint")}><Toggle disabled={ro} checked={dim.required} onChange={(v) => save.mutate({ required: v })} label={t("taxonomy.required")} /></div>
        <div className="flex items-center gap-2">
          <span className="text-sm text-fg-2">{t("taxonomy.severity")}</span>
          <Segmented size="sm" value={dim.severity} onChange={(v) => !ro && save.mutate({ severity: v })}
            options={(["low", "medium", "high", "critical"] as const).map((s) => ({ value: s, label: t(`severity.${s}` as TKey) }))} />
        </div>
        <div className="flex items-center gap-2">
          <span className="text-sm text-fg-2">{t("enforcement.label")}</span>
          <Segmented size="sm" value={dim.enforcement ?? "strict"} onChange={(v) => !ro && !save.isPending && save.mutate({ enforcement: v })}
            options={(["strict", "presence", "info"] as const).map((s) => ({ value: s, label: t(`enforcement.${s}` as TKey) }))} />
        </div>
      </div>
      <p className="mt-2 text-xs text-fg-3">{t(`enforcement.${dim.enforcement ?? "strict"}Hint` as TKey)}</p>
      {!dim.is_active && (
        <p className="mt-3 rounded-lg border border-warn/30 bg-warn/10 px-3 py-2 text-xs text-warn">{t("dimensions.inactiveBanner")}</p>
      )}

      <ol className="mt-4 grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
        {checks.map((c) => (
          <li key={c.label}>
            <button type="button" onClick={() => scrollTo(c.target)}
              className={cn("flex w-full items-center gap-2 rounded-lg border px-3 py-2 text-left text-sm transition hover:border-accent/60",
                c.ok ? "border-ok/40 bg-ok/10" : "border-line-strong")}>
              {c.ok ? <CheckCircle2 className="h-4 w-4 shrink-0 text-ok" /> : <Circle className="h-4 w-4 shrink-0 text-fg-2" />}
              <span className="flex-1">{t(c.label)}</span>
              {c.hint && <span className="font-mono text-xs text-fg-2">{c.hint}</span>}
            </button>
          </li>
        ))}
      </ol>
    </Card>
  );
}
