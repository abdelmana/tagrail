import { ArrowLeft, ArrowUpDown, Link2, Loader2, Plus, Search, X } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { fmtNumber } from "../../lib/format";
import { useToast } from "../../lib/toast-context";
import { Popover } from "../ui/Popover";
import { FieldEditor, FilterChip } from "./FilterChip";
import { OptionList } from "./OptionList";
import { isActive, type FilterField, type FilterOption, type FilterValue } from "./types";

const DEBOUNCE_MS = 250;

function SearchField({ value, onChange, placeholder }: { value: string; onChange: (v: string) => void; placeholder: string }) {
  const { t } = useI18n();
  const ref = useRef<HTMLInputElement>(null);
  const [draft, setDraft] = useState(value);
  const [seen, setSeen] = useState(value);
  if (value !== seen) {  // external change (clear all, link): follow it
    setSeen(value);
    setDraft(value);
  }
  useEffect(() => {
    if (draft === value) return;
    const id = window.setTimeout(() => onChange(draft), DEBOUNCE_MS);
    return () => window.clearTimeout(id);
  }, [draft, value, onChange]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (e.key !== "/" || el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)) return;
      e.preventDefault();
      ref.current?.focus();
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);
  return (
    <div className="relative min-w-[200px] flex-1 sm:max-w-xs">
      <Search className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-fg-3" />
      <input ref={ref} value={draft} onChange={(e) => setDraft(e.target.value)} placeholder={placeholder} aria-label={placeholder}
        onKeyDown={(e) => { if (e.key === "Enter") onChange(draft); if (e.key === "Escape" && draft) { e.stopPropagation(); setDraft(""); onChange(""); } }}
        className="h-8 w-full rounded-full border border-line bg-panel-2/60 pl-8 pr-14 text-xs outline-none transition placeholder:text-fg-3 focus:border-accent/60 focus:bg-panel" />
      {draft ? (
        <button type="button" onClick={() => { setDraft(""); onChange(""); }} aria-label={t("filters.clear")}
          className="absolute right-2 top-1/2 -translate-y-1/2 rounded-full p-0.5 text-fg-3 hover:text-fg"><X className="h-3.5 w-3.5" /></button>
      ) : (
        <kbd className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 rounded border border-line px-1.5 font-mono text-2xs text-fg-3">/</kbd>
      )}
    </div>
  );
}

function AddFilter({ fields, values, onChange }: { fields: FilterField[]; values: Record<string, FilterValue>; onChange: (k: string, v: FilterValue) => void }) {
  const { t } = useI18n();
  const ref = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [pick, setPick] = useState<string | null>(null);
  const field = fields.find((f) => f.key === pick);
  const close = () => { setOpen(false); setPick(null); };
  if (!fields.length) return null;
  return (
    <>
      <button ref={ref} type="button" onClick={() => (open ? close() : setOpen(true))} aria-haspopup="menu" aria-expanded={open}
        className="inline-flex h-7 items-center gap-1 rounded-full px-2.5 text-xs text-fg-2 outline-none transition hover:bg-panel-2 hover:text-fg focus-visible:ring-2 focus-visible:ring-accent/60">
        <Plus className="h-3.5 w-3.5" />{t("filters.add")}
      </button>
      <Popover anchor={ref} open={open} onClose={close} label={t("filters.add")}>
        {field ? (
          <>
            <button type="button" onClick={() => setPick(null)} className="flex w-full items-center gap-1.5 border-b border-line px-3 py-2 text-xs font-medium text-fg-2 hover:text-fg">
              <ArrowLeft className="h-3.5 w-3.5" />{field.label}
            </button>
            <FieldEditor field={field} value={values[field.key]} onChange={(v) => onChange(field.key, v)} onDone={close} />
          </>
        ) : (
          <OptionList label={t("filters.filterBy")} selected={[]}
            options={fields.map((f) => ({ value: f.key, label: f.label, icon: f.icon ? <span className="text-fg-3 [&>svg]:h-3.5 [&>svg]:w-3.5">{f.icon}</span> : undefined }))}
            onToggle={setPick} />
        )}
      </Popover>
    </>
  );
}

function SortMenu({ value, options, onChange }: { value: string; options: FilterOption[]; onChange: (v: string) => void }) {
  const { t } = useI18n();
  const ref = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const label = options.find((o) => o.value === value)?.label ?? value;
  return (
    <>
      <button ref={ref} type="button" onClick={() => setOpen((o) => !o)} aria-haspopup="listbox" aria-expanded={open}
        className="inline-flex h-7 items-center gap-1.5 rounded-full px-2.5 text-xs text-fg-2 outline-none hover:bg-panel-2 hover:text-fg focus-visible:ring-2 focus-visible:ring-accent/60">
        <ArrowUpDown className="h-3.5 w-3.5" /><span className="hidden sm:inline">{t("filters.sort", { label })}</span>
      </button>
      <Popover anchor={ref} open={open} onClose={() => setOpen(false)} align="end" width={240} label={t("filters.sort", { label })}>
        <OptionList label={t("filters.sort", { label })} options={options} selected={[value]} onToggle={(v) => { onChange(v); setOpen(false); }} />
      </Popover>
    </>
  );
}

export interface FilterBarProps {
  fields: FilterField[];
  values: Record<string, FilterValue>;
  onChange: (key: string, v: FilterValue) => void;
  onClear: () => void;
  search?: { value: string; onChange: (v: string) => void; placeholder: string };
  quick?: { value: string; onChange: (v: string) => void; options: { value: string; label: string; count?: number }[] };
  sort?: { value: string; options: FilterOption[]; onChange: (v: string) => void };
  total?: number; totalLabel?: (n: string) => string; fetching?: boolean;
  actions?: ReactNode; className?: string; copyLink?: boolean;
}

/** Modern filter bar: search, quick toggle, filter chips (+ Filtre), sort, results count and "clear all". */
export function FilterBar({ fields, values, onChange, onClear, search, quick, sort, total, totalLabel, fetching, actions, className, copyLink = true }: FilterBarProps) {
  const { t, locale } = useI18n();
  const toast = useToast();
  const shown = fields.filter((f) => isActive(f, values[f.key]) || (f.pinned && !f.hidden));
  const more = fields.filter((f) => !shown.includes(f) && !f.hidden);
  const active = fields.filter((f) => isActive(f, values[f.key])).length + (search?.value ? 1 : 0)
    + (quick && quick.value !== quick.options[0]?.value ? 1 : 0);
  return (
    <div className={cn("rounded-2xl border border-line bg-panel/60 p-2 backdrop-blur", className)}>
      <div className="flex flex-wrap items-center gap-2">
        {search && <SearchField {...search} />}
        {quick && (
          <div role="radiogroup" className="inline-flex h-8 items-center rounded-full border border-line bg-panel-2/60 p-0.5">
            {quick.options.map((o) => (
              <button key={o.value} type="button" role="radio" aria-checked={quick.value === o.value} onClick={() => quick.onChange(o.value)}
                className={cn("h-7 rounded-full px-3 text-xs font-medium transition",
                  quick.value === o.value ? "bg-panel text-fg shadow-sm ring-1 ring-line-strong" : "text-fg-2 hover:text-fg")}>
                {o.label}{o.count !== undefined && <span className="ml-1 font-mono text-2xs text-fg-3">{fmtNumber(o.count, locale)}</span>}
              </button>
            ))}
          </div>
        )}
        {shown.map((f) => <FilterChip key={f.key} field={f} value={values[f.key]} onChange={(v) => onChange(f.key, v)} />)}
        <AddFilter fields={more} values={values} onChange={onChange} />
        <div className="ml-auto flex flex-wrap items-center gap-1">
          {total !== undefined && (
            <span className="inline-flex items-center gap-1.5 px-2 text-xs text-fg-3" aria-live="polite">
              {fetching && <Loader2 className="h-3 w-3 animate-spin" />}
              {(totalLabel ?? ((n: string) => t("filters.results", { n })))(fmtNumber(total, locale))}
            </span>
          )}
          {sort && <SortMenu {...sort} />}
          {active > 0 && (
            <button type="button" onClick={onClear} className="inline-flex h-7 items-center gap-1 rounded-full px-2.5 text-xs text-fg-2 hover:bg-panel-2 hover:text-fg">
              <X className="h-3.5 w-3.5" />{t("filters.clearAll", { n: active })}
            </button>
          )}
          {copyLink && active > 0 && (
            <button type="button" title={t("filters.copyLink")} aria-label={t("filters.copyLink")}
              onClick={() => { void navigator.clipboard?.writeText(window.location.href); toast.push(t("filters.linkCopied"), "ok"); }}
              className="inline-flex h-7 w-7 items-center justify-center rounded-full text-fg-3 hover:bg-panel-2 hover:text-fg">
              <Link2 className="h-3.5 w-3.5" />
            </button>
          )}
          {actions}
        </div>
      </div>
    </div>
  );
}
