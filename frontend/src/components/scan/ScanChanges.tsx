import { useQuery } from "@tanstack/react-query";
import { AlertOctagon, ChevronRight, Plus, Repeat2, Trash2 } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useI18n } from "../../i18n";
import { api, type ScanChangeGroup, type ScanChangeItem, type ScanChangeKind, type ScanDetail } from "../../lib/api";
import { cn } from "../../lib/cn";
import { fmtNumber } from "../../lib/format";
import { Badge } from "../ui/Badge";
import { Toggle } from "../ui/Field";
import { ErrorState, LoadingBlock } from "../ui/States";
import { Tabs } from "../ui/Tabs";

const GROUP_ITEMS = 50;

/** Resources created / deleted since the previous scan, grouped by type, churn (rotating backups…) folded away. */
export function ScanChanges({ d }: { d: ScanDetail }) {
  const { t, locale } = useI18n();
  const [kind, setKind] = useState<ScanChangeKind>("discovered");
  const [hideRotation, setHideRotation] = useState(true);
  const q = useQuery({ queryKey: ["scans", d.id, "changes", kind], queryFn: () => api.scans.changes(d.id, kind) });
  const deleted = d.deleted ?? 0;

  let body;
  if (!d.previous) body = <p className="px-4 py-4 text-xs text-fg-3">{t("scanCenter.changes.initial")}</p>;
  else if (d.discovered + deleted === 0) body = <p className="px-4 py-4 text-xs text-fg-3">{t("scanCenter.changes.stable")}</p>;
  else if (q.isError) body = <div className="p-4"><ErrorState error={q.error} /></div>;
  else if (q.isPending) body = <div className="p-4"><LoadingBlock rows={3} /></div>;
  else {
    const rotation = q.data.groups.filter((g) => g.rotation);
    const shown = hideRotation ? q.data.groups.filter((g) => !g.rotation) : q.data.groups;
    body = (
      <>
        {kind === "discovered" && q.data.items.length > 0 && (
          <div className="border-b border-line">
            <div className="flex items-center gap-1.5 px-4 pt-3 text-2xs font-medium uppercase tracking-wide text-bad">
              <AlertOctagon className="h-3 w-3" />{t("scanCenter.changes.toReview", { n: q.data.items.length })}
            </div>
            <ItemList items={q.data.items} />
          </div>
        )}
        {q.data.groups.length === 0 ? (
          <p className="px-4 py-4 text-xs text-fg-3">{t("scanCenter.changes.none")}</p>
        ) : (
          <ul className="divide-y divide-line">
            {shown.map((g) => <Group key={g.resource_type} scanId={d.id} kind={kind} g={g} />)}
          </ul>
        )}
        {rotation.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-2.5">
            <span className="text-2xs text-fg-3">
              {t("scanCenter.changes.rotationHint", { types: rotation.length, n: fmtNumber(rotation.reduce((s, g) => s + g.count, 0), locale) })}
            </span>
            <Toggle checked={hideRotation} onChange={setHideRotation} label={<span className="text-xs">{t("scanCenter.changes.hideRotation")}</span>} />
          </div>
        )}
      </>
    );
  }

  return (
    <section className="rounded-xl border border-line">
      <div className="border-b border-line px-4 pt-2.5">
        <h4 className="mb-1.5 text-sm font-semibold">{t("scanCenter.changes.title")}</h4>
        {d.previous && d.discovered + deleted > 0 && (
          <Tabs value={kind} onChange={setKind} className="border-b-0" tabs={[
            { value: "discovered", label: t("scanCenter.changes.discovered"), icon: <Plus className="h-3.5 w-3.5" />, count: d.discovered },
            { value: "deleted", label: t("scanCenter.changes.deleted"), icon: <Trash2 className="h-3.5 w-3.5" />, count: deleted },
          ]} />
        )}
      </div>
      {body}
    </section>
  );
}

function Group({ scanId, kind, g }: { scanId: string; kind: ScanChangeKind; g: ScanChangeGroup }) {
  const { t, locale } = useI18n();
  const [open, setOpen] = useState(false);
  const q = useQuery({
    queryKey: ["scans", scanId, "changes", kind, g.resource_type],
    queryFn: () => api.scans.changes(scanId, kind, g.resource_type, GROUP_ITEMS),
    enabled: open,
  });
  const accounts = g.accounts.slice(0, 2).map((a) => a.name || "?").join(", ") + (g.accounts.length > 2 ? ` +${g.accounts.length - 2}` : "");
  return (
    <li>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
        className="flex w-full items-center gap-3 px-4 py-2.5 text-left hover:bg-panel-2/40">
        <ChevronRight className={cn("h-4 w-4 shrink-0 text-fg-3 transition", open && "rotate-90")} />
        <span className="min-w-0 flex-1">
          <span className="block truncate font-mono text-xs">{g.resource_type}</span>
          <span className="block truncate text-2xs text-fg-3">{accounts}</span>
        </span>
        {g.non_compliant > 0 && <Badge tone="bad">{t("scanCenter.changes.nonCompliant", { n: g.non_compliant })}</Badge>}
        {g.rotation && (
          <Badge tone="neutral"><Repeat2 className="mr-1 inline h-3 w-3" />{t("scanCenter.changes.rotation", { d: g.discovered, x: g.deleted })}</Badge>
        )}
        <span className="w-12 shrink-0 text-right font-mono text-sm tabular-nums">{fmtNumber(g.count, locale)}</span>
      </button>
      {open && (
        <div className="bg-panel-2/20 pb-1">
          {q.isError ? <div className="p-3"><ErrorState error={q.error} /></div>
            : q.isPending ? <div className="p-3"><LoadingBlock rows={2} /></div>
              : <>
                <ItemList items={q.data.items} />
                {g.count > q.data.items.length && (
                  <p className="px-11 pb-2 text-2xs text-fg-3">{t("scanCenter.changes.more", { n: fmtNumber(g.count - q.data.items.length, locale) })}</p>
                )}
              </>}
        </div>
      )}
    </li>
  );
}

function ItemList({ items }: { items: ScanChangeItem[] }) {
  const navigate = useNavigate();
  return (
    <ul>
      {items.map((r) => (
        <li key={r.event_id}>
          <button type="button" onClick={() => navigate(`/app/inventory?resource=${r.resource_id}`)}
            className="flex w-full items-start gap-3 px-4 py-1.5 pl-11 text-left hover:bg-panel-2/40">
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm">{r.name}</span>
              <span className="block truncate text-2xs text-fg-3">{r.resource_type} · {r.account}{r.region ? ` · ${r.region}` : ""}</span>
            </span>
            {r.violations.length > 0 && <span className="max-w-[12rem] shrink-0 truncate font-mono text-2xs text-bad">{r.violations.join(", ")}</span>}
          </button>
        </li>
      ))}
    </ul>
  );
}
