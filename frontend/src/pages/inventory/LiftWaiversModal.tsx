import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RotateCcw } from "lucide-react";
import { useState } from "react";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Field, Input } from "../../components/ui/Field";
import { Modal } from "../../components/ui/Modal";
import { ErrorState, LoadingBlock } from "../../components/ui/States";
import { useI18n, type TKey } from "../../i18n";
import { ApiError, api, type WaiverLiftScope } from "../../lib/api";
import { fmtNumber } from "../../lib/format";
import { errMsg, useToast } from "../../lib/toast-context";

const TYPED_FROM = 10;

/** Bulk lift of the automatic waivers of one cause: server preview → confirmation (typed from 10) → proposals regenerated. */
export function LiftWaiversModal({ scope, onClose }: { scope: WaiverLiftScope; onClose: () => void }) {
  const { t, locale } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const [typed, setTyped] = useState("");
  const preview = useQuery({ queryKey: ["waivers", "lift-preview", scope], queryFn: () => api.inventory.liftPreview(scope) });
  const p = preview.data;
  const n = p?.total ?? 0;
  const lift = useMutation({
    mutationFn: () => api.inventory.liftWaivers(scope, n),
    onSuccess: (r) => {
      toast.push(t("waivers.lifted", { n: fmtNumber(r.lifted, locale) }), "ok");
      if (r.proposals_error) toast.push(r.proposals_error, "info");
      for (const key of ["waivers", "waiver-resources", "out-of-scope", "overview", "inventory"]) qc.invalidateQueries({ queryKey: [key] });
      onClose();
    },
    onError: (e) => {
      if (e instanceof ApiError && e.status === 409) {
        toast.push(t("waivers.liftConflict"), "info");
        setTyped("");
        preview.refetch();
      } else toast.push(errMsg(e), "bad");
    },
  });
  const ready = n > 0 && n <= (p?.limit ?? 0) && (n < TYPED_FROM || typed.trim() === String(n));

  return (
    <Modal open onClose={onClose} size="lg" title={t("waivers.liftTitle")} subtitle={t(`awsErrors.cause.${scope.cause}` as TKey)} footer={(
      <>
        <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
        {n > 0 && (
          <Button variant="primary" icon={<RotateCcw className="h-4 w-4" />} loading={lift.isPending} disabled={!ready} onClick={() => lift.mutate()}>
            {t("waivers.liftDo", { n: fmtNumber(n, locale) })}
          </Button>
        )}
      </>
    )}>
      {preview.isLoading ? <LoadingBlock rows={4} /> : preview.isError ? (
        <ErrorState error={preview.error} onRetry={() => preview.refetch()} />
      ) : p && (
        <div className="space-y-4 text-sm">
          <div className="rounded-xl border border-line bg-panel-2/40 p-4">
            <div className="font-medium">{n > 0 ? t("waivers.liftCount", { n: fmtNumber(n, locale) }) : t("waivers.noAuto")}</div>
            {n > p.limit && <p className="mt-1 text-xs text-warn">{t("waivers.liftLimit", { n: fmtNumber(p.limit, locale) })}</p>}
            {p.accounts.length > 0 && (
              <div className="mt-3 flex flex-wrap gap-1.5">
                {p.accounts.map((a) => <Badge key={a.account_id}>{a.name} · {fmtNumber(a.count, locale)}</Badge>)}
              </div>
            )}
            {p.types.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {p.types.map((x) => <Badge key={x.type} tone="neutral"><span className="font-mono">{x.type}</span> · {fmtNumber(x.count, locale)}</Badge>)}
              </div>
            )}
          </div>
          {!p.retryable && n > 0 && <p className="rounded-lg border border-warn/30 bg-warn/10 p-3 text-xs text-warn">{t("waivers.liftWarn")}</p>}
          {n > 0 && <p className="text-xs text-fg-2">{t("waivers.liftRegen")}</p>}
          {n >= TYPED_FROM && n <= p.limit && (
            <Field label={t("awsErrors.retry.typed", { n })}>
              <Input value={typed} inputMode="numeric" autoFocus onChange={(e) => setTyped(e.target.value)} />
            </Field>
          )}
        </div>
      )}
    </Modal>
  );
}
