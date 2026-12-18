import { useRef, useState } from "react";
import { Radar } from "lucide-react";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Popover } from "../../components/ui/Popover";
import { useScanCenter } from "../../components/scan/useScanCenter";
import { useI18n } from "../../i18n";
import type { FleetFreshness as Fleet } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { fmtRelative } from "../../lib/format";

/** Page subtitle: how recent the fleet state is (each account with its latest scan), with the late accounts on click. */
export function FleetFreshness({ fleet, scoped }: { fleet: Fleet; scoped: boolean }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const scanCenter = useScanCenter();
  const anchor = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const late = fleet.stale.length + fleet.never.length;
  if (!fleet.oldest) return <>{t("command.subtitle")}</>;
  const label = scoped && fleet.accounts === 1
    ? t("command.fleetAccount", { when: fmtRelative(fleet.oldest.at, locale) })
    : t("command.fleetFresh", { covered: fleet.covered, total: fleet.accounts, name: fleet.oldest.name, when: fmtRelative(fleet.oldest.at, locale) });
  const stale = new Set(fleet.stale.map((s) => s.account_id));
  return (
    <>
      <button ref={anchor} type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open}
        className={cn("rounded text-left underline decoration-dotted underline-offset-4 transition hover:text-fg", late && "text-warn")}>
        {label}{late > 0 && ` · ${t("command.fleetLate", { n: late })}`}
      </button>
      <Popover anchor={anchor} open={open} onClose={() => setOpen(false)} width={340} label={t("command.fleetTitle")}>
        <div className="border-b border-line px-4 py-3">
          <div className="text-sm font-semibold text-fg">{t("command.fleetTitle")}</div>
          <p className="mt-0.5 text-2xs text-fg-3">{t("command.fleetHint")}</p>
        </div>
        <ul className="max-h-72 divide-y divide-line overflow-y-auto text-sm">
          {fleet.never.map((a) => (
            <li key={a.account_id} className="flex items-center justify-between gap-2 px-4 py-2">
              <span className="truncate">{a.name}</span><Badge tone="bad">{t("command.fleetNever")}</Badge>
            </li>
          ))}
          {fleet.stale.map((a) => (
            <li key={a.account_id} className="flex items-center justify-between gap-2 px-4 py-2">
              <span className="truncate">{a.name}</span><Badge tone="warn">{fmtRelative(a.at, locale)}</Badge>
            </li>
          ))}
          {!stale.has(fleet.oldest.account_id) && (
            <li className="flex items-center justify-between gap-2 px-4 py-2 text-fg-2">
              <span className="truncate">{fleet.oldest.name}</span><span className="text-2xs text-fg-3">{fmtRelative(fleet.oldest.at, locale)}</span>
            </li>
          )}
        </ul>
        {late > 0 && can("inventory:scan") && (
          <div className="border-t border-line p-3">
            <Button size="sm" variant="secondary" className="w-full" icon={<Radar className="h-4 w-4" />}
              onClick={() => { setOpen(false); scanCenter.open("new"); }}>
              {t("command.fleetScanLate")}
            </Button>
          </div>
        )}
      </Popover>
    </>
  );
}
