import { ChevronDown, Radar } from "lucide-react";
import { useI18n } from "../../i18n";
import type { ScanBrief } from "../../lib/api";
import { cn } from "../../lib/cn";
import { Button } from "../ui/Button";
import { ProgressRing } from "./ScanCenter";
import { fmtDuration } from "./useScanCenter";

/** Top-bar scan control: a live pill while a scan runs, otherwise a split "Scan" button. */
export function ScanPill({ running, canScan, starting, onOpen, onStart }: {
  running: ScanBrief | null; canScan: boolean; starting: boolean; onOpen: (id: string) => void; onStart: () => void;
}) {
  const { t } = useI18n();
  if (running) {
    const pct = running.progress.percent ?? 0;
    const eta = running.progress.eta_s;
    return (
      <button
        type="button"
        onClick={() => onOpen(running.id)}
        title={t("scanCenter.pill")}
        aria-label={`${t("scanCenter.running")} ${Math.floor(pct)}%`}
        className="flex h-8 items-center gap-2 rounded-lg border border-accent/30 bg-accent/10 pl-1.5 pr-3 text-xs text-accent transition hover:border-accent/60 hover:bg-accent/15"
      >
        <ProgressRing value={pct} size={22} stroke={3} />
        <span className="font-mono font-semibold tabular-nums">{Math.floor(pct)}%</span>
        {eta !== null && eta !== undefined && <span className="hidden text-fg-3 md:inline">{t("scanCenter.eta", { t: fmtDuration(eta) })}</span>}
      </button>
    );
  }
  if (!canScan) return null;
  return (
    <div className="flex items-center">
      <Button size="sm" variant="outline" icon={<Radar className="h-4 w-4" />} loading={starting} onClick={onStart} className="rounded-r-none">
        <span className="hidden sm:inline">{t("shell.scan")}</span>
      </Button>
      <button
        type="button"
        onClick={() => onOpen("new")}
        title={t("scanCenter.scope")}
        aria-label={t("scanCenter.scope")}
        className={cn("flex h-8 items-center rounded-r-lg border border-l-0 border-line-strong px-1.5 text-fg-2 transition hover:border-accent/60 hover:text-fg")}
      >
        <ChevronDown className="h-4 w-4" />
      </button>
    </div>
  );
}
