import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ListPlus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Badge } from "../components/ui/Badge";
import { Card } from "../components/ui/Card";
import { ConfirmButton, PageHeader } from "../components/ui/Layout";
import { ErrorState, PageSkeleton } from "../components/ui/States";
import { Stepper } from "../components/ui/Stepper";
import { useI18n } from "../i18n";
import { api, type ValueImport } from "../lib/api";
import { useAuth } from "../lib/auth-context";
import { fmtNumber } from "../lib/format";
import { errMsg, useToast } from "../lib/toast-context";
import { ReviewStep } from "./taxonomy/imports/ReviewStep";
import { StructureStep } from "./taxonomy/imports/StructureStep";
import { ValidateStep } from "./taxonomy/imports/ValidateStep";
import { ITEM_STATUSES, importStatusTone, itemStatusTone } from "./taxonomy/imports/importUi";

export default function ValueImportPage() {
  const { id = "" } = useParams();
  const q = useQuery({ queryKey: ["value-import", id], queryFn: () => api.valueImports.get(id) });
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (q.isPending) return <PageSkeleton />;
  return <Wizard key={q.data.id} imp={q.data} />;
}

function Wizard({ imp }: { imp: ValueImport }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const draft = imp.status === "draft";
  const ro = !can("taxonomy:write") || !draft;
  const [step, setStep] = useState(draft ? 1 : 3);
  // Block body: recent Chrome returns a Promise from smooth scrollTo, which React would call as a cleanup.
  useEffect(() => {
    window.scrollTo({ top: 0, behavior: "smooth" });
  }, [step]);
  const discard = useMutation({
    mutationFn: () => api.valueImports.discard(imp.id),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["value-imports"] }); navigate(`/app/taxonomy?tab=import`); },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const s = imp.stats;
  const d = imp.dimension;

  return (
    <div>
      <PageHeader
        icon={<ListPlus />}
        title={t("valueImport.wizardTitle", { key: d.key })}
        subtitle={imp.source_kind === "file" ? imp.source_name : imp.source_kind === "connector" ? t("valueImport.fromConnector", { name: imp.source_name }) : t("valueImport.pasted")}
        actions={<Link to={`/app/taxonomy?dim=${encodeURIComponent(d.key)}`} className="inline-flex items-center gap-1 text-sm text-fg-2 hover:text-fg"><ArrowLeft className="h-4 w-4" /> {t("valueImport.backToDimension")}</Link>}
      />
      <div className="mb-6 flex flex-wrap items-center gap-2">
        <Badge tone={importStatusTone(imp.status)}>{t(`valueImport.state.${imp.status}`)}</Badge>
        <Badge className="font-mono">{d.value_type}</Badge>
        <Badge className="font-mono">{t("valueImport.case")}: {d.case_policy}</Badge>
        {d.pattern && <Badge className="font-mono">/{d.pattern}/</Badge>}
        {d.parent_key && <Badge tone="violet" className="font-mono">↑ {d.parent_key}</Badge>}
        {d.sensitive && <Badge tone="warn">{t("valueImport.sensitive")}</Badge>}
      </div>
      <Card className="mb-6 p-4">
        <Stepper current={step} steps={[t("valueImport.stepSource"), t("valueImport.stepStructure"), t("valueImport.stepReview"), t("valueImport.stepValidate")]} />
      </Card>
      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_280px]">
        <div className="min-w-0 animate-fade-up">
          {step === 1 && <StructureStep imp={imp} ro={ro} onNext={() => setStep(2)} />}
          {step === 2 && <ReviewStep imp={imp} ro={ro} onBack={() => setStep(1)} onNext={() => setStep(3)} />}
          {step === 3 && <ValidateStep imp={imp} ro={!can("taxonomy:write")} onBack={draft ? () => setStep(2) : undefined} />}
        </div>
        <aside className="space-y-4">
          <Card className="p-4" aria-live="polite">
            <div className="label mb-3">{t("valueImport.summary")}</div>
            <div className="mb-3 font-display text-2xl font-semibold">{fmtNumber(s.total ?? 0, locale)} <span className="text-sm font-normal text-fg-3">{t("valueImport.values")}</span></div>
            <ul className="space-y-1.5 text-sm">
              {ITEM_STATUSES.filter((k) => s.status?.[k]).map((k) => (
                <li key={k} className="flex items-center justify-between">
                  <Badge tone={itemStatusTone(k)}>{t(`valueImport.status.${k}`)}</Badge>
                  <span className="font-mono text-xs">{fmtNumber(s.status?.[k] ?? 0, locale)}</span>
                </li>
              ))}
            </ul>
            {draft && (
              <div className="mt-4 border-t border-line pt-3 text-xs text-fg-2">
                <div className="flex justify-between"><span>{t("valueImport.decision.create")}</span><span className="font-mono">{s.decision?.create ?? 0}</span></div>
                <div className="flex justify-between"><span>{t("valueImport.decision.alias")}</span><span className="font-mono">{s.decision?.alias ?? 0}</span></div>
                <div className="flex justify-between"><span>{t("valueImport.decision.update")}</span><span className="font-mono">{s.decision?.update ?? 0}</span></div>
                <div className="flex justify-between"><span>{t("valueImport.decision.reactivate")}</span><span className="font-mono">{s.decision?.reactivate ?? 0}</span></div>
              </div>
            )}
          </Card>
          {draft && can("taxonomy:write") && (
            <ConfirmButton size="sm" variant="ghost" className="w-full" icon={<Trash2 className="h-4 w-4" />}
              title={t("valueImport.discard")} message={t("valueImport.discardText")} onConfirm={() => discard.mutateAsync()}>
              {t("valueImport.discard")}
            </ConfirmButton>
          )}
          <p className="px-1 text-xs text-fg-3">{t("valueImport.safety")}</p>
        </aside>
      </div>
    </div>
  );
}
