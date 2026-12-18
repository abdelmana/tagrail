import { useQuery } from "@tanstack/react-query";
import { ScrollText, Search } from "lucide-react";
import { useState } from "react";
import { Card } from "../../components/ui/Card";
import { Input } from "../../components/ui/Field";
import { Pagination, Th } from "../../components/ui/Layout";
import { EmptyState, ErrorState, LoadingBlock } from "../../components/ui/States";
import { useI18n } from "../../i18n";
import { api } from "../../lib/api";
import { fmtDate } from "../../lib/format";

const LIMIT = 50;

export function AuditTab() {
  const { t, locale } = useI18n();
  const [actor, setActor] = useState("");
  const [action, setAction] = useState("");
  const [offset, setOffset] = useState(0);
  const q = useQuery({ queryKey: ["audit", actor, action, offset], queryFn: () => api.audit({ actor, action, offset, limit: LIMIT }), placeholderData: (p) => p });
  return (
    <div>
      <div className="mb-4 flex flex-wrap gap-2">
        <div className="relative w-full max-w-xs">
          <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-fg-3" />
          <Input className="pl-8" placeholder={t("audit.actor")} value={actor} onChange={(e) => { setActor(e.target.value); setOffset(0); }} />
        </div>
        <Input className="max-w-xs font-mono" placeholder={t("audit.action")} value={action} onChange={(e) => { setAction(e.target.value); setOffset(0); }} />
      </div>
      <Card className="overflow-hidden">
        {q.isError ? <ErrorState error={q.error} /> : q.isPending ? <LoadingBlock rows={6} /> : q.data.items.length === 0 ? <EmptyState icon={<ScrollText />} title={t("audit.empty")} /> : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-b border-line bg-panel-2/40"><tr><Th>{t("insights.when")}</Th><Th>{t("audit.actor")}</Th><Th>{t("audit.action")}</Th><Th>{t("audit.target")}</Th><Th>{t("audit.detail")}</Th><Th>IP</Th></tr></thead>
              <tbody className="divide-y divide-line">
                {q.data.items.map((e) => (
                  <tr key={e.id}>
                    <td className="whitespace-nowrap px-4 py-2.5 text-xs text-fg-2">{fmtDate(e.at, locale)}</td>
                    <td className="px-4 py-2.5 text-xs">{e.actor}</td>
                    <td className="px-4 py-2.5 font-mono text-xs text-accent">{e.action}</td>
                    <td className="px-4 py-2.5 font-mono text-2xs text-fg-3">{e.target_type}{e.target_id ? `:${e.target_id.slice(0, 8)}` : ""}</td>
                    <td className="max-w-[360px] truncate px-4 py-2.5 font-mono text-2xs text-fg-2" title={JSON.stringify(e.detail)}>{JSON.stringify(e.detail)}</td>
                    <td className="px-4 py-2.5 font-mono text-2xs text-fg-3">{e.ip ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <Pagination offset={offset} limit={LIMIT} total={q.data?.total ?? 0} onChange={setOffset} />
      </Card>
    </div>
  );
}
