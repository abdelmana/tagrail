import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Download, FileJson, FileSpreadsheet, LayoutTemplate, Upload, Zap } from "lucide-react";
import { useState } from "react";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Card, CardHeader } from "../../components/ui/Card";
import { Segmented, Textarea } from "../../components/ui/Field";
import { LoadingBlock } from "../../components/ui/States";
import { useI18n } from "../../i18n";
import { api, type Taxonomy } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { fmtNumber, fmtPct } from "../../lib/format";
import { errMsg, useToast } from "../../lib/toast-context";
import { ImportSourceCard } from "./imports/ImportSourceCard";

export function ImportTab({ taxonomy, dimensionId }: { taxonomy?: Taxonomy; dimensionId?: string | null }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const write = can("taxonomy:write");
  const templates = useQuery({ queryKey: ["templates"], queryFn: api.taxonomy.templates });
  const [json, setJson] = useState("");
  const [mode, setMode] = useState<"merge" | "replace">("merge");

  const done = (msg: string) => {
    toast.push(msg, "ok");
    qc.invalidateQueries({ queryKey: ["taxonomy"] });
  };
  const applyTpl = useMutation({
    mutationFn: api.taxonomy.applyTemplate,
    onSuccess: (r) => done(t("importer.templateApplied", { d: r.dimensions ?? 0, r: r.rules ?? 0 })),
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const importJson = useMutation({
    mutationFn: () => api.taxonomy.import(JSON.parse(json), mode),
    onSuccess: (r) => {
      done(t("importer.imported", { d: r.dimensions ?? 0, v: r.values_created ?? 0, r: r.rules ?? 0 }));
      setJson("");
    },
    onError: (e) => toast.push(e instanceof SyntaxError ? t("importer.invalidJson") : errMsg(e), "bad"),
  });
  const importCsv = useMutation({
    mutationFn: (f: File) => api.taxonomy.importCsv(f, mode),
    onSuccess: () => done(t("importer.csvImported")),
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const impact = useMutation({ mutationFn: (dry: boolean) => api.taxonomy.reevaluate(dry), onError: (e) => toast.push(errMsg(e), "bad") });

  const exportJson = async () => {
    const data = await api.taxonomy.export();
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = "tagrail-taxonomy.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return (
    <div className="space-y-4">
      <ImportSourceCard key={dimensionId ?? ""} taxonomy={taxonomy} dimensionId={dimensionId} />
      <Card>
        <CardHeader icon={<LayoutTemplate className="h-4 w-4" />} title={t("importer.templates")} subtitle={t("importer.templatesHint")} />
        <div className="grid gap-3 p-5 md:grid-cols-3">
          {templates.isPending ? <LoadingBlock rows={2} /> : templates.data?.map((tpl) => (
            <div key={tpl.id} className="flex flex-col rounded-xl border border-line bg-panel-2/40 p-4">
              <div className="font-display font-semibold">{tpl.name}</div>
              <p className="mt-1 flex-1 text-xs text-fg-3">{tpl.description}</p>
              <div className="mt-3 flex flex-wrap gap-1">{tpl.dimensions.map((d) => <Badge key={d} className="font-mono">{d}</Badge>)}</div>
              {write && (
                <Button size="sm" variant="secondary" className="mt-4" loading={applyTpl.isPending && applyTpl.variables === tpl.id} onClick={() => applyTpl.mutate(tpl.id)}>
                  {t("importer.apply")}
                </Button>
              )}
            </div>
          ))}
        </div>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader
            icon={<FileJson className="h-4 w-4" />}
            title={t("importer.json")}
            subtitle={t("importer.jsonHint")}
            actions={<Button size="sm" variant="ghost" icon={<Download className="h-4 w-4" />} onClick={() => void exportJson()}>{t("importer.export")}</Button>}
          />
          <div className="space-y-4 p-5">
            <Textarea className="min-h-[200px] font-mono text-xs" value={json} onChange={(e) => setJson(e.target.value)} placeholder='{"dimensions":[{"key":"Environment","value_type":"enum","values":[{"value":"prod"}]}],"rules":[]}' disabled={!write} />
            <div className="flex flex-wrap items-center justify-between gap-3">
              <Segmented value={mode} onChange={setMode} size="sm" options={[{ value: "merge", label: t("taxonomy.modeMerge") }, { value: "replace", label: t("taxonomy.modeReplace") }]} />
              <div className="flex gap-2">
                {write && (
                  <label className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-lg border border-line px-3 text-xs text-fg-2 hover:border-accent/40">
                    <Upload className="h-3.5 w-3.5" /> {t("importer.file")}
                    <input type="file" accept=".json,application/json" className="hidden" onChange={async (e) => { const f = e.target.files?.[0]; if (f) setJson(await f.text()); e.target.value = ""; }} />
                  </label>
                )}
                <Button size="sm" variant="primary" disabled={!write || !json.trim()} loading={importJson.isPending} onClick={() => importJson.mutate()}>{t("common.import")}</Button>
              </div>
            </div>
          </div>
        </Card>

        <Card>
          <CardHeader icon={<FileSpreadsheet className="h-4 w-4" />} title={t("importer.csv")} subtitle={t("importer.csvHint")} actions={<Badge>{t("valueImport.advanced")}</Badge>} />
          <div className="space-y-4 p-5">
            <pre className="rounded-lg bg-panel-2/60 p-3 font-mono text-2xs text-fg-2">dimension,value,label,parent{"\n"}Environment,prod,Production,{"\n"}Team,checkout,Checkout squad,Retail</pre>
            {write && (
              <label className={cn("flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-line p-8 text-sm text-fg-3 transition hover:border-accent/50 hover:text-fg", importCsv.isPending && "opacity-50")}>
                <Upload className="h-5 w-5" />
                {t("importer.dropCsv")}
                <input type="file" accept=".csv,text/csv" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) importCsv.mutate(f); e.target.value = ""; }} />
              </label>
            )}
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader icon={<Zap className="h-4 w-4" />} title={t("importer.impact")} subtitle={t("importer.impactHint")} actions={
          <>
            <Button size="sm" variant="secondary" loading={impact.isPending && impact.variables === true} onClick={() => impact.mutate(true)}>{t("importer.simulate")}</Button>
            {write && <Button size="sm" variant="primary" loading={impact.isPending && impact.variables === false} onClick={() => impact.mutate(false)}>{t("importer.applyNow")}</Button>}
          </>
        } />
        <div className="p-5">
          {impact.data ? (
            <div className="flex flex-wrap items-center gap-6">
              <div className="text-center"><div className="label">{t("importer.before")}</div><div className="font-display text-3xl font-semibold">{fmtPct(impact.data.rate_before, locale)}</div></div>
              <ArrowRight className="h-5 w-5 text-fg-3" />
              <div className="text-center"><div className="label">{t("importer.after")}</div><div className={cn("font-display text-3xl font-semibold", (impact.data.rate_after ?? 0) >= (impact.data.rate_before ?? 0) ? "text-ok" : "text-bad")}>{fmtPct(impact.data.rate_after, locale)}</div></div>
              <div className="ml-auto space-y-1 text-sm text-fg-2">
                <div>{t("importer.resources", { n: fmtNumber(impact.data.total, locale) })}</div>
                <div className="text-ok">{t("importer.newlyCompliant", { n: impact.data.newly_compliant })}</div>
                <div className="text-bad">{t("importer.newlyNon", { n: Math.max(0, impact.data.compliant_before - impact.data.compliant_after + impact.data.newly_compliant) })}</div>
                {!impact.data.dry_run && <Badge tone="ok">{t("importer.applied")}</Badge>}
              </div>
            </div>
          ) : (
            <p className="text-sm text-fg-3">{t("importer.impactEmpty")}</p>
          )}
        </div>
      </Card>
    </div>
  );
}
