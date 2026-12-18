import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useI18n } from "../../../i18n";
import { api, type Dimension, type DimensionInput } from "../../../lib/api";
import { fmtPct } from "../../../lib/format";
import { errMsg, useToast } from "../../../lib/toast-context";

export function useInvalidateReferential() {
  const qc = useQueryClient();
  return (dimId?: string) => {
    qc.invalidateQueries({ queryKey: ["taxonomy"] });
    qc.invalidateQueries({ queryKey: ["completeness"] });
    if (dimId) {
      qc.invalidateQueries({ queryKey: ["observed", dimId] });
      qc.invalidateQueries({ queryKey: ["values", dimId] });
      qc.invalidateQueries({ queryKey: ["values-all", dimId] });
    }
  };
}

/** Partial update of a dimension: only the patched fields are sent. */
export function useSaveDimension(dim: Dimension) {
  const { t, locale } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const invalidate = useInvalidateReferential();
  return useMutation({
    mutationFn: (patch: Partial<DimensionInput>) => api.taxonomy.updateDimension(dim.id, { key: dim.key, ...patch }),
    onSuccess: (d) => {
      if (d.reevaluated) {
        toast.push(t("dimensions.reevaluated", {
          before: fmtPct(d.reevaluated.rate_before, locale), after: fmtPct(d.reevaluated.rate_after, locale),
        }), "ok");
        qc.invalidateQueries();
        return;
      }
      toast.push(t("common.saved"), "ok");
      invalidate(dim.id);
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
}
