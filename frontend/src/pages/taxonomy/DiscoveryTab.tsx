import { useQuery } from "@tanstack/react-query";
import { Compass, Plus } from "lucide-react";
import { useSearchParams } from "react-router-dom";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Card, CardHeader } from "../../components/ui/Card";
import { MiniBar } from "../../components/ui/Charts";
import { EmptyState, ErrorState, LoadingBlock } from "../../components/ui/States";
import { useI18n } from "../../i18n";
import { api } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { fmtNumber } from "../../lib/format";

export function DiscoveryTab() {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const [, setParams] = useSearchParams();
  const q = useQuery({ queryKey: ["discover"], queryFn: api.taxonomy.discover });
  const adopt = (key: string) => setParams({ tab: "dimensions", create: key });

  return (
    <Card className="overflow-hidden">
      <CardHeader icon={<Compass className="h-4 w-4" />} title={t("discovery.title")} subtitle={t("discovery.subtitle", { n: fmtNumber(q.data?.resources, locale) })} />
      <div className="p-4">
        {q.isError ? <ErrorState error={q.error} /> : q.isPending ? <LoadingBlock rows={6} /> : q.data.keys.length === 0 ? (
          <EmptyState icon={<Compass />} title={t("discovery.empty")} description={t("discovery.emptyText")} />
        ) : (
          <div className="overflow-x-auto rounded-xl border border-line">
            <table className="w-full text-sm">
              <thead className="bg-panel-2/50">
                <tr>
                  <th className="label px-4 py-2 text-left">{t("discovery.key")}</th>
                  <th className="label px-4 py-2 text-left">{t("discovery.coverage")}</th>
                  <th className="label px-4 py-2 text-left">{t("discovery.distinct")}</th>
                  <th className="label px-4 py-2 text-left">{t("discovery.topValues")}</th>
                  <th className="label px-4 py-2 text-left">{t("discovery.status")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {q.data.keys.map((k) => (
                  <tr key={k.key}>
                    <td className="px-4 py-2.5 font-mono text-xs font-semibold">{k.key}</td>
                    <td className="px-4 py-2.5"><MiniBar value={k.coverage} /></td>
                    <td className="px-4 py-2.5 text-xs text-fg-2">{fmtNumber(k.distinct_values, locale)}</td>
                    <td className="max-w-[360px] px-4 py-2.5">
                      <div className="flex flex-wrap gap-1">
                        {k.top_values.slice(0, 6).map((v) => (
                          <span key={v.value} className="rounded bg-panel-2 px-1.5 py-0.5 font-mono text-2xs text-fg-2">{v.value || "∅"} <span className="text-fg-3">{v.count}</span></span>
                        ))}
                      </div>
                    </td>
                    <td className="px-4 py-2.5">
                      {k.mapped_to ? (
                        <Badge tone={k.mapped_to === k.key ? "ok" : "warn"}>{k.mapped_to === k.key ? t("discovery.governed") : t("discovery.alias", { key: k.mapped_to })}</Badge>
                      ) : can("taxonomy:write") ? (
                        <Button size="xs" variant="secondary" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => adopt(k.key)}>
                          {t("discovery.adopt")}
                        </Button>
                      ) : (
                        <Badge>{t("discovery.ungoverned")}</Badge>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </Card>
  );
}
