import { useMutation, useQuery } from "@tanstack/react-query";
import { Cable, ClipboardPaste, FileUp, History, ListPlus, Upload } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Badge } from "../../../components/ui/Badge";
import { Button } from "../../../components/ui/Button";
import { Card, CardHeader } from "../../../components/ui/Card";
import { Field, Segmented, Select, Textarea } from "../../../components/ui/Field";
import { useI18n } from "../../../i18n";
import { api, type Taxonomy, type ValueImport } from "../../../lib/api";
import { useAuth } from "../../../lib/auth-context";
import { cn } from "../../../lib/cn";
import { errMsg, useToast } from "../../../lib/toast-context";
import { importStatusTone } from "./importUi";

const EXAMPLES = [
  "prod, preprod; dev\nsandbox",
  "code\tlibellé\nfin\tFinances\nrh\tRessources humaines",
  '{"data":{"items":[{"code":"APP1","name":"Billing"},{"code":"APP2","name":"CRM"}]}}',
];

/** Step 1 of the value import wizard: pick the dimension and the source (paste or file). */
export function ImportSourceCard({ taxonomy, dimensionId }: { taxonomy?: Taxonomy; dimensionId?: string | null }) {
  const { t } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const navigate = useNavigate();
  const [dim, setDim] = useState(dimensionId ?? "");
  const [mode, setMode] = useState<"paste" | "file">("paste");
  const [text, setText] = useState("");
  const write = can("taxonomy:write");
  const dims = taxonomy?.dimensions ?? [];

  const create = useMutation({
    mutationFn: (src: { text?: string; file?: File }) => api.valueImports.create(dim, src),
    onSuccess: (imp) => navigate(`/app/taxonomy/imports/${imp.id}`),
    onError: (e) => toast.push(errMsg(e), "bad"),
  });

  return (
    <Card>
      <CardHeader icon={<ListPlus className="h-4 w-4" />} title={t("valueImport.title")} subtitle={t("valueImport.subtitle")} />
      <div className="space-y-4 p-5">
        <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_auto] md:items-end">
          <Field label={t("valueImport.targetDimension")}>
            <Select value={dim} onChange={(e) => setDim(e.target.value)} disabled={!write}>
              <option value="">{t("valueImport.chooseDimension")}</option>
              {dims.map((d) => <option key={d.id} value={d.id}>{d.key}{d.label ? ` — ${d.label}` : ""}</option>)}
            </Select>
          </Field>
          <Segmented value={mode} onChange={setMode} size="sm" options={[
            { value: "paste", label: t("valueImport.paste") },
            { value: "file", label: t("valueImport.file") },
          ]} />
        </div>
        {mode === "paste" ? (
          <div className="space-y-2">
            <Textarea className="min-h-[160px] font-mono text-xs" value={text} onChange={(e) => setText(e.target.value)}
              placeholder={t("valueImport.pastePh")} disabled={!write} aria-label={t("valueImport.paste")} />
            <div className="flex flex-wrap items-center gap-2 text-xs text-fg-3">
              <span>{t("valueImport.examples")}</span>
              {EXAMPLES.map((ex, i) => (
                <button key={i} type="button" className="rounded-md border border-line px-2 py-0.5 hover:border-accent/50 hover:text-fg" onClick={() => setText(ex)} disabled={!write}>
                  {t(i === 0 ? "valueImport.exampleList" : i === 1 ? "valueImport.exampleExcel" : "valueImport.exampleJson")}
                </button>
              ))}
              <Button size="sm" variant="primary" className="ml-auto" icon={<ClipboardPaste className="h-4 w-4" />}
                disabled={!write || !dim || !text.trim()} loading={create.isPending} onClick={() => create.mutate({ text })}>
                {t("valueImport.analyze")}
              </Button>
            </div>
          </div>
        ) : (
          <label className={cn("flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-line p-8 text-sm text-fg-3 transition hover:border-accent/50 hover:text-fg",
            (!dim || !write || create.isPending) && "pointer-events-none opacity-50")}>
            <Upload className="h-5 w-5" />
            {dim ? t("valueImport.drop") : t("valueImport.chooseDimensionFirst")}
            <span className="text-2xs">{t("valueImport.fileTypes")}</span>
            <input type="file" accept=".csv,.tsv,.txt,.json,text/csv,application/json,text/plain" className="hidden"
              onChange={(e) => { const f = e.target.files?.[0]; if (f) create.mutate({ file: f }); e.target.value = ""; }} />
          </label>
        )}
        <ImportHistory dimensionId={dimensionId ?? undefined} />
      </div>
    </Card>
  );
}

function ImportHistory({ dimensionId }: { dimensionId?: string }) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const list = useQuery({ queryKey: ["value-imports", dimensionId ?? "all"], queryFn: () => api.valueImports.list({ dimension_id: dimensionId }) });
  const rows: ValueImport[] = (list.data ?? []).slice(0, 8);
  if (!rows.length) return null;
  return (
    <div className="space-y-1.5 border-t border-line pt-4">
      <div className="label flex items-center gap-1.5"><History className="h-3.5 w-3.5" /> {t("valueImport.history")}</div>
      {rows.map((r) => (
        <button key={r.id} type="button" onClick={() => navigate(`/app/taxonomy/imports/${r.id}`)}
          className="flex w-full items-center gap-3 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-panel-2">
          <Badge tone={importStatusTone(r.status)}>{t(`valueImport.state.${r.status}`)}</Badge>
          <span className="font-mono text-xs">{r.dimension.key}</span>
          <span className="truncate text-xs text-fg-3">
            {r.source_kind === "file" ? <><FileUp className="mr-1 inline h-3 w-3" />{r.source_name}</>
              : r.source_kind === "connector" ? <><Cable className="mr-1 inline h-3 w-3" />{t("valueImport.fromConnector", { name: r.source_name })}</>
              : t("valueImport.pasted")}
            {" · "}{t("valueImport.nValues", { n: r.stats.total ?? 0 })}
          </span>
          <span className="ml-auto text-2xs text-fg-3">{r.created_by} · {r.created_at?.slice(0, 16).replace("T", " ")}</span>
        </button>
      ))}
    </div>
  );
}
