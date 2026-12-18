import { Badge } from "../../components/ui/Badge";
import { useI18n, type TKey } from "../../i18n";
import type { ErrorGroup, ErrorGroupBy } from "../../lib/api";
import { causeTone } from "./groups";

export function GroupTitle({ g, by }: { g: ErrorGroup; by: ErrorGroupBy }) {
  const { t } = useI18n();
  if (by === "account") return <span className="font-medium">{g.account_name || t("awsErrors.noAccount")}</span>;
  if (by === "type") return <span className="font-mono text-xs">{g.resource_type || t("awsErrors.noType")}</span>;
  return (
    <span className="flex flex-wrap items-center gap-2">
      <Badge tone={causeTone(g.cause)}>{t(`awsErrors.cause.${g.cause}` as TKey)}</Badge>
      {g.action ? <span className="font-mono text-xs">{g.action}</span>
        : g.cause === "AccessDenied" && <span className="text-xs text-fg-3">{t("awsErrors.noAction")}</span>}
      {g.policy && g.policy !== "identity" && <span className="text-2xs text-fg-3">· {t(`awsErrors.policy.${g.policy}` as TKey)}</span>}
    </span>
  );
}
