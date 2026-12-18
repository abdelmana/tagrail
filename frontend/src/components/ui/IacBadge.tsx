import { Code2, Hand } from "lucide-react";
import { useI18n } from "../../i18n";
import type { ManagedBy } from "../../lib/api";
import { Badge } from "./Badge";

export function IacBadge({ managedBy, tool }: { managedBy: ManagedBy | null | undefined; tool?: string | null }) {
  const { t } = useI18n();
  if (managedBy === "iac") return <Badge tone="accent"><Code2 className="h-3 w-3" /> {tool || t("iac.iac")}</Badge>;
  if (managedBy === "manual") return <Badge tone="warn"><Hand className="h-3 w-3" /> {t("iac.manual")}</Badge>;
  return null;
}
