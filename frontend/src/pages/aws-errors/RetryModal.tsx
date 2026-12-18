import { useMutation, useQuery } from "@tanstack/react-query";
import { RotateCcw } from "lucide-react";
import { useState } from "react";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Field, Input } from "../../components/ui/Field";
import { Modal } from "../../components/ui/Modal";
import { ErrorState, LoadingBlock } from "../../components/ui/States";
import { useI18n, type TKey } from "../../i18n";
import { ApiError, api, type ErrorFilter } from "../../lib/api";
import { fmtNumber } from "../../lib/format";
import { errMsg, useToast } from "../../lib/toast-context";

const TYPED_FROM = 10;

/** Retry after a fix on AWS: server preview (exclusions, waivers lifted, four-eyes) → confirmation, typed from 10. */
export function RetryModal({ filter, onClose, onDone }: {
  filter: ErrorFilter; onClose: () => void; onDone: (jobId: string | null) => void;
}) {
  const { t, locale } = useI18n();
  const toast = useToast();
  const [fixed, setFixed] = useState(false);
  const [typed, setTyped] = useState("");
  const preview = useQuery({ queryKey: ["aws-errors", "retry-preview", filter], queryFn: () => api.remediation.retryPreview(filter) });
  const p = preview.data;
  const n = p?.will_retry ?? 0;
  const start = useMutation({
    mutationFn: () => api.remediation.retry(filter, n, p!.token),
    onSuccess: (r) => {
      if (r.needs_approval) toast.push(t("awsErrors.retry.pending", { n: fmtNumber(r.reopened, locale) }), "info");
      onDone(r.job?.id ?? null);
    },
    onError: (e) => {
      if (e instanceof ApiError && e.status === 409) {
        toast.push(t("awsErrors.retry.conflict"), "info");
        setTyped("");
        preview.refetch();
      } else toast.push(errMsg(e), "bad");
    },
  });
  const excluded = Object.entries(p?.excluded ?? {}).filter(([, v]) => v);
  const ready = fixed && n > 0 && (n < TYPED_FROM || typed.trim() === String(n));

  return (
    <Modal open onClose={onClose} size="lg" title={t("awsErrors.retry.title")} footer={(
      <>
        <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
        {p && n > 0 && (
          <Button variant="primary" icon={<RotateCcw className="h-4 w-4" />} loading={start.isPending} disabled={!ready} onClick={() => start.mutate()}>
            {t(p.needs_approval ? "awsErrors.retry.reopen" : "awsErrors.retry.start", { n: fmtNumber(n, locale) })}
          </Button>
        )}
      </>
    )}>
      {preview.isLoading ? <LoadingBlock rows={4} /> : preview.isError ? (
        <ErrorState error={preview.error} onRetry={() => preview.refetch()} />
      ) : p && (
        <div className="space-y-4 text-sm">
          <div className="rounded-xl border border-line bg-panel-2/40 p-4">
            <div className="font-medium">
              {n > 0 ? t("awsErrors.retry.willRetry", { n: fmtNumber(n, locale) }) : t("awsErrors.retry.nothing")}
            </div>
            {p.total > p.will_retry && <p className="mt-1 text-xs text-warn">{t("awsErrors.retry.limit", { n: fmtNumber(p.limit, locale) })}</p>}
            {p.by_account.length > 0 && (
              <div className="mt-3">
                <div className="label mb-1.5">{t("awsErrors.retry.byAccount")}</div>
                <div className="flex flex-wrap gap-1.5">
                  {p.by_account.map((a) => <Badge key={a.account_id} tone="neutral">{a.name} · {fmtNumber(a.count, locale)}</Badge>)}
                </div>
              </div>
            )}
          </div>
          {p.waived > 0 && <p className="text-xs text-fg-2">{t("awsErrors.retry.lift", { n: fmtNumber(p.waived, locale) })}</p>}
          {excluded.length > 0 && (
            <ul className="space-y-0.5 text-xs text-fg-3">
              {excluded.map(([k, v]) => <li key={k}>{t(`awsErrors.retry.excluded.${k}` as TKey, { n: fmtNumber(v ?? 0, locale) })}</li>)}
            </ul>
          )}
          {p.needs_approval && <p className="rounded-lg border border-warn/30 bg-warn/10 p-3 text-xs text-warn">{t("awsErrors.retry.fourEyes")}</p>}
          {n > 0 && (
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={fixed} onChange={(e) => setFixed(e.target.checked)} className="accent-[rgb(var(--accent))]" />
              {t("awsErrors.retry.fixed")}
            </label>
          )}
          {n >= TYPED_FROM && fixed && (
            <Field label={t("awsErrors.retry.typed", { n })}>
              <Input value={typed} inputMode="numeric" autoFocus onChange={(e) => setTyped(e.target.value)} />
            </Field>
          )}
        </div>
      )}
    </Modal>
  );
}
