import { useQuery } from "@tanstack/react-query";
import { ChevronDown, Download, FileSpreadsheet, FileText } from "lucide-react";
import { useRef, useState } from "react";
import { useI18n, type TKey } from "../../i18n";
import { api, ApiError } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { fmtNumber } from "../../lib/format";
import { errMsg, useToast } from "../../lib/toast-context";
import { Button } from "../ui/Button";
import { Field, Segmented } from "../ui/Field";
import { Modal } from "../ui/Modal";
import { Popover } from "../ui/Popover";

// Optional sheets of backend/app/services/xlsx_report.py (OPTIONAL_SHEETS); the read-me and the summary are always in.
const SHEETS = ["accounts", "types", "causes", "missing", "resources", "waivers", "regressions", "trends", "taxonomy"] as const;
type Sheet = (typeof SHEETS)[number];
const MAX_DETAIL_ROWS = 100_000;
const PERIODS = ["7", "30", "90"] as const;

export interface ExportScope {
  accountIds: string[];
  resourceTypes: string[];
  /** Names shown in the modal, in the same order as accountIds. */
  accountLabels?: string[];
}

/** "Export" menu: Excel report (modal) or raw CSV. Hidden without reports:export. */
export function ExportMenu({ scope, onCsv, otherFilters = false }: { scope: ExportScope; onCsv: () => void; otherFilters?: boolean }) {
  const { t } = useI18n();
  const { can } = useAuth();
  const anchor = useRef<HTMLSpanElement>(null);
  const [open, setOpen] = useState(false);
  const [excel, setExcel] = useState(false);
  if (!can("reports:export")) return null;
  const item = "flex w-full items-start gap-3 px-3 py-2.5 text-left hover:bg-panel-2 focus:bg-panel-2 focus:outline-none";
  return (
    <>
      <span ref={anchor} className="inline-flex">
        <Button size="sm" variant="secondary" icon={<Download className="h-4 w-4" />} aria-haspopup="menu" aria-expanded={open}
          onClick={() => setOpen((o) => !o)}>
          {t("export.button")}
          <ChevronDown className="h-3.5 w-3.5" />
        </Button>
      </span>
      <Popover anchor={anchor} open={open} onClose={() => setOpen(false)} width={300} align="end" label={t("export.button")}>
        <div role="menu" className="py-1">
          <button type="button" role="menuitem" autoFocus className={item} onClick={() => { setOpen(false); setExcel(true); }}>
            <FileSpreadsheet className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
            <span>
              <span className="block text-sm font-medium">{t("export.excel")} <span className="text-xs font-normal text-ok">({t("export.recommended")})</span></span>
              <span className="block text-xs text-fg-3">{t("export.excelHint")}</span>
            </span>
          </button>
          <button type="button" role="menuitem" className={item} onClick={() => { setOpen(false); onCsv(); }}>
            <FileText className="mt-0.5 h-4 w-4 shrink-0 text-fg-3" />
            <span>
              <span className="block text-sm font-medium">{t("export.csv")}</span>
              <span className="block text-xs text-fg-3">{t("export.csvHint")}</span>
            </span>
          </button>
        </div>
      </Popover>
      {excel && <ExcelModal scope={scope} otherFilters={otherFilters} onClose={() => setExcel(false)} />}
    </>
  );
}

function ExcelModal({ scope, otherFilters, onClose }: { scope: ExportScope; otherFilters: boolean; onClose: () => void }) {
  const { t, locale } = useI18n();
  const toast = useToast();
  const [days, setDays] = useState<(typeof PERIODS)[number]>("30");
  const [sheets, setSheets] = useState<Set<Sheet>>(() => new Set(SHEETS));
  const [busy, setBusy] = useState(false);
  // Same filters as the backend detail sheet (account and type only, waived resources included).
  const estimate = useQuery({
    queryKey: ["export-estimate", scope.accountIds, scope.resourceTypes],
    queryFn: () => api.inventory.list({ account_id: scope.accountIds, resource_type: scope.resourceTypes, limit: 1 }),
  });
  const total = estimate.data?.total;
  const toggle = (s: Sheet) => setSheets((cur) => { const n = new Set(cur); if (n.has(s)) n.delete(s); else n.add(s); return n; });

  const submit = async () => {
    setBusy(true);
    try {
      await api.reports.complianceXlsx({
        account_id: scope.accountIds, resource_type: scope.resourceTypes, days: Number(days), lang: locale,
        sheets: sheets.size === SHEETS.length ? "" : sheets.size ? SHEETS.filter((s) => sheets.has(s)).join(",") : "none",
      });
      toast.push(t("export.done"), "ok");
      onClose();
    } catch (e) {
      toast.push(e instanceof ApiError && e.status === 429 ? t("export.tooMany") : errMsg(e), "bad");
    } finally {
      setBusy(false);
    }
  };

  const labels = scope.accountLabels?.length ? scope.accountLabels : scope.accountIds;
  return (
    <Modal open onClose={busy ? () => undefined : onClose} title={t("export.title")} subtitle={t("export.lang")}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy}>{t("common.cancel")}</Button>
          <Button variant="primary" icon={<Download className="h-4 w-4" />} loading={busy} onClick={submit}>
            {busy ? t("export.generating") : t("export.download")}
          </Button>
        </>
      }>
      <div className="space-y-5">
        <div>
          <div className="text-xs font-medium text-fg-2">{t("export.scope")}</div>
          <div className="mt-1.5 flex flex-wrap gap-1.5 text-xs">
            {!labels.length && !scope.resourceTypes.length && <span className="rounded-md bg-panel-2 px-2 py-1">{t("export.allEstate")}</span>}
            {labels.map((l) => <span key={l} className="rounded-md bg-panel-2 px-2 py-1">{l}</span>)}
            {scope.resourceTypes.map((r) => <span key={r} className="rounded-md bg-panel-2 px-2 py-1 font-mono">{r}</span>)}
          </div>
          {otherFilters && <p className="mt-2 text-xs text-warn">{t("export.otherFilters")}</p>}
        </div>
        <Field label={t("export.period")}>
          <div>
            <Segmented value={days} onChange={setDays} options={PERIODS.map((p) => ({ value: p, label: t("export.days", { n: p }) }))} />
          </div>
        </Field>
        <fieldset>
          <legend className="text-xs font-medium text-fg-2">{t("export.sheets")}</legend>
          <p className="mt-0.5 text-xs text-fg-3">{t("export.always")}</p>
          <div className="mt-2 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
            {SHEETS.map((s) => (
              <label key={s} className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={sheets.has(s)} onChange={() => toggle(s)} className="accent-[rgb(var(--accent))]" />
                {t(`export.sheet.${s}` as TKey)}
              </label>
            ))}
          </div>
        </fieldset>
        {sheets.has("resources") && total !== undefined && (
          <div className="rounded-lg border border-line bg-panel-2 px-3 py-2 text-xs">
            <div>{t("export.estimate", { n: fmtNumber(Math.min(total, MAX_DETAIL_ROWS), locale) })}</div>
            {total > MAX_DETAIL_ROWS && <div className="mt-1 text-warn">{t("export.truncated", { n: fmtNumber(total, locale) })}</div>}
          </div>
        )}
      </div>
    </Modal>
  );
}
