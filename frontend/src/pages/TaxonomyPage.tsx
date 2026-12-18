import { useQuery } from "@tanstack/react-query";
import { Beaker, Cable, Compass, FileJson, ListTree, Scale, ShieldCheck } from "lucide-react";
import { useSearchParams } from "react-router-dom";
import { Badge } from "../components/ui/Badge";
import { PageHeader } from "../components/ui/Layout";
import { ErrorState } from "../components/ui/States";
import { Tabs } from "../components/ui/Tabs";
import { useI18n } from "../i18n";
import { api } from "../lib/api";
import { ConnectorsTab } from "./taxonomy/ConnectorsTab";
import { DimensionsTab } from "./taxonomy/DimensionsTab";
import { DiscoveryTab } from "./taxonomy/DiscoveryTab";
import { ImportTab } from "./taxonomy/ImportTab";
import { PlaygroundTab } from "./taxonomy/PlaygroundTab";
import { RulesTab } from "./taxonomy/RulesTab";

type Tab = "dimensions" | "rules" | "discovery" | "playground" | "import" | "connectors";

export default function TaxonomyPage() {
  const { t } = useI18n();
  const [params, setParams] = useSearchParams();
  const tab = (params.get("tab") as Tab) || "dimensions";
  const tax = useQuery({ queryKey: ["taxonomy"], queryFn: api.taxonomy.get });
  // Scheduled syncs open drafts on their own: the tab shows how many connectors wait for a decision (red if one fails).
  const connectors = useQuery({ queryKey: ["connectors"], queryFn: api.taxonomy.connectors, refetchInterval: 5 * 60_000 });
  const failed = connectors.data?.filter((c) => c.enabled && c.last_status === "failed").length ?? 0;
  const toReview = connectors.data?.filter((c) => c.draft_id).length ?? 0;
  const alert = failed + toReview > 0
    ? { tone: failed ? ("bad" as const) : ("warn" as const), count: failed + toReview, title: t("connectors.tabAlert", { review: toReview, failed }) }
    : undefined;

  return (
    <div>
      <PageHeader
        icon={<ShieldCheck />}
        title={t("taxonomy.title")}
        subtitle={t("taxonomy.subtitle")}
        actions={tax.data && <Badge tone="accent" className="font-mono">v{tax.data.version}</Badge>}
      />
      <Tabs
        value={tab}
        onChange={(v) => setParams({ tab: v }, { replace: true })}
        className="mb-6"
        tabs={[
          { value: "dimensions", label: t("taxonomy.tabDimensions"), icon: <ListTree className="h-4 w-4" />, count: tax.data?.dimensions.length },
          { value: "rules", label: t("taxonomy.tabRules"), icon: <Scale className="h-4 w-4" />, count: tax.data?.rules.length },
          { value: "discovery", label: t("taxonomy.tabDiscovery"), icon: <Compass className="h-4 w-4" /> },
          { value: "playground", label: t("taxonomy.tabPlayground"), icon: <Beaker className="h-4 w-4" /> },
          { value: "import", label: t("taxonomy.tabImport"), icon: <FileJson className="h-4 w-4" /> },
          { value: "connectors", label: t("taxonomy.tabConnectors"), icon: <Cable className="h-4 w-4" />, alert },
        ]}
      />
      {tax.isError ? (
        <ErrorState error={tax.error} onRetry={() => tax.refetch()} />
      ) : (
        <div className="animate-fade-up">
          {tab === "dimensions" && <DimensionsTab taxonomy={tax.data} />}
          {tab === "rules" && <RulesTab taxonomy={tax.data} />}
          {tab === "discovery" && <DiscoveryTab />}
          {tab === "playground" && <PlaygroundTab />}
          {tab === "import" && <ImportTab taxonomy={tax.data} dimensionId={params.get("dim_id")} />}
          {tab === "connectors" && <ConnectorsTab taxonomy={tax.data} />}
        </div>
      )}
    </div>
  );
}
