import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, CheckCircle2, ListTree, Undo2 } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Button } from "../../../components/ui/Button";
import { Card, CardHeader, StatCard } from "../../../components/ui/Card";
import { Field, Input } from "../../../components/ui/Field";
import { ConfirmButton } from "../../../components/ui/Layout";
import { Modal } from "../../../components/ui/Modal";
import { useI18n } from "../../../i18n";
import { api, type ValueImport } from "../../../lib/api";
import { fmtNumber } from "../../../lib/format";
import { errMsg, useToast } from "../../../lib/toast-context";

/** Step 4: recap, explicit confirmation, write in one transaction; afterwards the batch can be reverted. */
export function ValidateStep({ imp, ro, onBack }: { imp: ValueImport; ro: boolean; onBack?: () => void }) {
  const { t, locale } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const dec = imp.stats.decision ?? {};
  const updates = imp.stats.updates ?? 0;
  const writes = (dec.create ?? 0) + (dec.alias ?? 0) + (dec.update ?? 0) + (dec.reactivate ?? 0);
  const done = (d: ValueImport) => {
    qc.setQueryData(["value-import", imp.id], (old: ValueImport | undefined) => ({ ...old, ...d, structure: old?.structure }));
    qc.invalidateQueries({ queryKey: ["value-imports"] });
    qc.invalidateQueries({ queryKey: ["taxonomy"] });
    qc.invalidateQueries({ queryKey: ["values"] });
  };
  const apply = useMutation({
    mutationFn: () => api.valueImports.apply(imp.id, updates ? Number(typed) : undefined),
    onSuccess: (d) => { setOpen(false); done(d); toast.push(t("valueImport.appliedToast", { n: d.result?.created ?? 0 }), "ok"); },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const revert = useMutation({
    mutationFn: () => api.valueImports.revert(imp.id),
    onSuccess: (d) => {
      done(d);
      toast.push(t("valueImport.revertedToast", { n: d.revert.deleted }), "ok");
      if (d.revert.kept.length) toast.push(t("valueImport.revertKept", { list: d.revert.kept.slice(0, 10).join(", ") }), "info");
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const dimLink = `/app/taxonomy?dim=${encodeURIComponent(imp.dimension.key)}`;

  if (imp.status !== "draft") {
    const r = imp.result;
    return (
      <Card>
        <CardHeader icon={<CheckCircle2 className="h-4 w-4" />} title={t(`valueImport.state.${imp.status}`)}
          subtitle={imp.applied_by ? t("valueImport.appliedBy", { who: imp.applied_by, at: imp.applied_at?.slice(0, 16).replace("T", " ") ?? "" }) : undefined} />
        {r && (
          <div className="grid gap-3 p-5 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard label={t("valueImport.decision.create")} value={fmtNumber(r.created, locale)} />
            <StatCard label={t("valueImport.decision.alias")} value={fmtNumber(r.aliases, locale)} />
            <StatCard label={t("valueImport.decision.update")} value={fmtNumber(r.updates, locale)} />
            <StatCard label={t("valueImport.stale")} value={fmtNumber(r.stale, locale)} />
          </div>
        )}
        <div className="flex flex-wrap gap-2 border-t border-line p-5">
          <Link to={dimLink}><Button variant="secondary" icon={<ListTree className="h-4 w-4" />}>{t("valueImport.seeValues")}</Button></Link>
          {imp.status === "applied" && !ro && (
            <ConfirmButton variant="danger" icon={<Undo2 className="h-4 w-4" />} title={t("valueImport.revert")} message={t("valueImport.revertText")}
              onConfirm={() => revert.mutateAsync()}>{t("valueImport.revert")}</ConfirmButton>
          )}
        </div>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader icon={<CheckCircle2 className="h-4 w-4" />} title={t("valueImport.recap")} subtitle={t("valueImport.recapHint")} />
      <div className="grid gap-3 p-5 sm:grid-cols-2 lg:grid-cols-5">
        <StatCard label={t("valueImport.decision.create")} value={fmtNumber(dec.create ?? 0, locale)} />
        <StatCard label={t("valueImport.decision.alias")} value={fmtNumber(dec.alias ?? 0, locale)} />
        <StatCard label={t("valueImport.fieldsUpdated")} value={fmtNumber(updates, locale)} />
        <StatCard label={t("valueImport.decision.reactivate")} value={fmtNumber(dec.reactivate ?? 0, locale)} />
        <StatCard label={t("valueImport.decision.skip")} value={fmtNumber(dec.skip ?? 0, locale)} />
      </div>
      {updates > 0 && (
        <div className="mx-5 mb-4 flex items-start gap-2 rounded-xl border border-warn/30 bg-warn/5 p-3 text-sm text-fg-2">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warn" /> {t("valueImport.updatesWarning", { n: updates })}
        </div>
      )}
      <div className="flex justify-between gap-2 border-t border-line p-5">
        {onBack ? <Button variant="ghost" icon={<ArrowLeft className="h-4 w-4" />} onClick={onBack}>{t("valueImport.stepReview")}</Button> : <span />}
        {!ro && <Button variant="primary" disabled={!writes} onClick={() => { setTyped(""); setOpen(true); }}>{t("valueImport.integrate")}</Button>}
      </div>
      <Modal open={open} onClose={() => setOpen(false)} size="sm" title={t("valueImport.confirmTitle")}
        footer={<>
          <Button variant="ghost" onClick={() => setOpen(false)}>{t("common.cancel")}</Button>
          <Button variant="primary" loading={apply.isPending} disabled={updates > 0 && Number(typed) !== updates} onClick={() => apply.mutate()}>{t("valueImport.integrate")}</Button>
        </>}>
        <p className="text-sm text-fg-2">{t("valueImport.confirmText", { n: writes, key: imp.dimension.key })}</p>
        {updates > 0 && (
          <Field className="mt-4" label={t("valueImport.typeUpdates", { n: updates })}>
            <Input inputMode="numeric" autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} />
          </Field>
        )}
      </Modal>
    </Card>
  );
}
