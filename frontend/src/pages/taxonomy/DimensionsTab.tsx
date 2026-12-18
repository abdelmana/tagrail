import { useQuery } from "@tanstack/react-query";
import { Compass, FileJson, ShieldCheck, Wand2 } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { EmptyState, LoadingBlock } from "../../components/ui/States";
import { useI18n } from "../../i18n";
import { useAiScreen } from "../../lib/ai-context";
import { api, type Completeness, type Dimension, type ObservedValues, type Taxonomy } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { fmtNumber } from "../../lib/format";
import { AdvancedDrawer } from "./dimensions/AdvancedDrawer";
import { DimensionHeader } from "./dimensions/DimensionHeader";
import { DimensionList } from "./dimensions/DimensionList";
import { DimensionWizard } from "./dimensions/DimensionWizard";
import { FormatSection } from "./dimensions/FormatSection";
import { ObservedTriage } from "./dimensions/ObservedTriage";
import { usageByValue } from "./dimensions/observedGroups";
import { useSaveDimension } from "./dimensions/useDimension";
import { ValuesTable } from "./dimensions/ValuesTable";

export function DimensionsTab({ taxonomy }: { taxonomy?: Taxonomy }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const [selected, setSelected] = useState<string | null>(null);
  const [advanced, setAdvanced] = useState(false);
  const wizardKey = params.get("create");
  const wizardOpen = params.has("create");
  const openWizard = (key = "") => setParams({ tab: "dimensions", create: key }, { replace: true });
  const closeWizard = () => setParams({ tab: "dimensions" }, { replace: true });

  const completeness = useQuery({ queryKey: ["completeness"], queryFn: api.taxonomy.completeness, staleTime: 60_000 });
  const discover = useQuery({ queryKey: ["discover"], queryFn: api.taxonomy.discover, staleTime: 5 * 60_000 });
  const dims = taxonomy?.dimensions ?? [];
  const dimParam = params.get("dim")?.toLowerCase();
  const current = dims.find((d) => d.id === selected) ?? dims.find((d) => d.key.toLowerCase() === dimParam) ?? dims[0] ?? null;
  useAiScreen({ dimension: current?.key });
  const observed = useQuery({
    queryKey: ["observed", current?.id],
    queryFn: () => api.taxonomy.observed(current?.id ?? ""),
    enabled: !!current,
    staleTime: 5 * 60_000,
  });
  const compMap = new Map((completeness.data ?? []).map((c) => [c.dimension_id, c]));
  const undiscovered = (discover.data?.keys ?? []).filter((k) => !k.mapped_to).length;

  if (!taxonomy) return <LoadingBlock rows={6} />;

  const wizard = wizardOpen && (
    <DimensionWizard initialKey={wizardKey || undefined} onClose={closeWizard} onCreated={(id) => { closeWizard(); setSelected(id); }} />
  );

  if (dims.length === 0) {
    return (
      <Card>
        <EmptyState
          icon={<ShieldCheck />}
          title={t("dimensions.emptyTitle")}
          description={discover.data?.resources ? t("dimensions.emptyText", { k: undiscovered, n: fmtNumber(discover.data.resources, locale) }) : t("dimensions.emptyNoInventory")}
          action={can("taxonomy:write") && (
            <div className="flex flex-wrap justify-center gap-2">
              <Button variant="primary" icon={<Compass className="h-4 w-4" />} onClick={() => openWizard()}>{t("dimensions.startDiscovered")}</Button>
              <Button variant="secondary" icon={<Wand2 className="h-4 w-4" />} onClick={() => openWizard()}>{t("dimensions.startScratch")}</Button>
              <Button variant="ghost" icon={<FileJson className="h-4 w-4" />} onClick={() => setParams({ tab: "import" })}>{t("dimensions.startImport")}</Button>
            </div>
          )}
        />
        {wizard}
      </Card>
    );
  }

  return (
    <div className="grid gap-4 lg:grid-cols-[300px,1fr]">
      <DimensionList
        dims={dims}
        completeness={compMap}
        selected={current?.id ?? null}
        onSelect={setSelected}
        onCreate={() => openWizard()}
        undiscovered={undiscovered}
        onDiscover={() => setParams({ tab: "discovery" })}
      />
      {current && (
        <DimensionDetail key={current.id} dim={current} completeness={compMap.get(current.id)} observed={observed.data}
          observedLoading={observed.isPending} observedError={observed.error} onAdvanced={() => setAdvanced(true)} onDeleted={() => setSelected(null)} />
      )}
      {advanced && current && <AdvancedDrawer dim={current} dims={dims} onClose={() => setAdvanced(false)} />}
      {wizard}
    </div>
  );
}

function DimensionDetail({
  dim,
  completeness,
  observed,
  observedLoading,
  observedError,
  onAdvanced,
  onDeleted,
}: {
  dim: Dimension;
  completeness?: Completeness;
  observed?: ObservedValues;
  observedLoading: boolean;
  observedError: unknown;
  onAdvanced: () => void;
  onDeleted: () => void;
}) {
  const save = useSaveDimension(dim);
  const usage = usageByValue(observed?.items ?? []);
  return (
    <div className="min-w-0 space-y-4">
      <DimensionHeader dim={dim} completeness={completeness} observed={observed} onAdvanced={onAdvanced} onDeleted={onDeleted} />
      <FormatSection key={`${dim.id}-${dim.value_type}-${dim.pattern}-${dim.case_policy}`} dim={dim} keys={[dim.key, ...dim.aliases]}
        onSave={(f) => save.mutateAsync(f)} />
      <ValuesTable dim={dim} usage={usage} />
      <ObservedTriage dim={dim} observed={observed} loading={observedLoading} error={observedError} />
    </div>
  );
}
