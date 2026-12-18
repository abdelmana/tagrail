import { ChevronDown, X } from "lucide-react";
import { useRef, useState } from "react";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { Popover } from "../ui/Popover";
import { OptionList } from "./OptionList";
import { asList, isActive, optionLabel, type FilterField, type FilterValue } from "./types";

/** Editing body of one field (option list or range), shared by chips and the "+ Filtre" menu. */
export function FieldEditor({ field, value, onChange, onDone }: {
  field: FilterField; value: FilterValue | undefined; onChange: (v: FilterValue) => void; onDone: () => void;
}) {
  const { t } = useI18n();
  if (field.type === "range") {
    const n = typeof value === "number" ? value : field.min;
    return (
      <div className="space-y-3 p-3">
        <div className="flex items-center justify-between text-xs">
          <span className="text-fg-2">{field.label}</span>
          <span className="font-mono font-semibold">{field.format(n)}</span>
        </div>
        <input type="range" min={field.min} max={field.max} step={field.step} value={n} aria-label={field.label}
          onChange={(e) => onChange(Number(e.target.value))} className="w-full accent-[rgb(var(--accent))]" autoFocus />
        {field.presets && (
          <div className="flex flex-wrap gap-1.5">
            {field.presets.map((p) => (
              <button key={p} type="button" onClick={() => { onChange(p); onDone(); }}
                className={cn("rounded-full border px-2 py-0.5 text-2xs", n === p ? "border-accent bg-accent/10 text-fg" : "border-line-strong text-fg-2 hover:text-fg")}>
                {field.format(p)}
              </button>
            ))}
            <button type="button" onClick={() => { onChange(field.min); onDone(); }} className="ml-auto text-2xs text-fg-3 hover:text-fg">{t("filters.clear")}</button>
          </div>
        )}
      </div>
    );
  }
  const multi = field.type === "select" && !!field.multi;
  const selected = field.type === "tristate" ? [String(value ?? field.default)] : asList(value);
  return (
    <OptionList options={field.options} selected={selected} multi={multi} mono={field.mono} label={field.label}
      onToggle={(v) => {
        if (!multi) {
          onChange(field.type === "select" && selected[0] === v ? null : v);
          onDone();
          return;
        }
        onChange(selected.includes(v) ? selected.filter((x) => x !== v) : [...selected, v]);
      }}
      onOnly={multi ? (v) => { onChange([v]); onDone(); } : undefined} />
  );
}

/** "Champ : valeur ▾ ×" pill; opens its editor in a popover. */
export function FilterChip({ field, value, onChange }: { field: FilterField; value: FilterValue | undefined; onChange: (v: FilterValue) => void }) {
  const { t } = useI18n();
  const ref = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const active = isActive(field, value);
  const list = field.type === "range" ? [] : field.type === "tristate" ? [String(value ?? field.default)] : asList(value);
  const shown = field.type === "range"
    ? (active ? field.format(Number(value)) : "")
    : list.length ? `${optionLabel(field, list[0])}${list.length > 1 ? ` +${list.length - 1}` : ""}` : "";
  const reset = () => onChange(field.type === "tristate" ? field.default : field.type === "range" ? field.min : null);
  return (
    <span className={cn("inline-flex h-7 max-w-full items-center rounded-full border text-xs transition",
      active ? "border-accent/40 bg-accent/10" : "border-dashed border-line-strong text-fg-2 hover:border-accent/50")}>
      <button ref={ref} type="button" onClick={() => setOpen((o) => !o)} aria-haspopup="listbox" aria-expanded={open}
        className="inline-flex min-w-0 items-center gap-1.5 rounded-full py-1 pl-2.5 pr-1.5 outline-none focus-visible:ring-2 focus-visible:ring-accent/60">
        {field.icon && <span className="text-fg-3 [&>svg]:h-3.5 [&>svg]:w-3.5">{field.icon}</span>}
        <span className={active ? "text-fg-3" : ""}>{field.label}{active ? " :" : ""}</span>
        {active && <span className={cn("truncate font-medium text-fg", field.mono && "font-mono")}>{shown}</span>}
        <ChevronDown className="h-3 w-3 shrink-0 text-fg-3" />
      </button>
      {active && (
        <button type="button" onClick={reset} aria-label={t("filters.remove", { label: field.label })}
          className="mr-1 rounded-full p-0.5 text-fg-3 hover:bg-panel-2 hover:text-fg">
          <X className="h-3 w-3" />
        </button>
      )}
      <Popover anchor={ref} open={open} onClose={() => setOpen(false)} label={field.label}>
        <FieldEditor field={field} value={value} onChange={onChange} onDone={() => { setOpen(false); ref.current?.focus(); }} />
      </Popover>
    </span>
  );
}
