import { Check, Search } from "lucide-react";
import { useId, useRef, useState, type KeyboardEvent } from "react";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { fmtNumber } from "../../lib/format";
import type { FilterOption } from "./types";

const SEARCH_ABOVE = 7;

/** Searchable, keyboard-driven list of options (single or multi). Changes apply immediately. */
export function OptionList({ options, selected, multi, onToggle, onOnly, mono, label }: {
  options: FilterOption[]; selected: string[]; multi?: boolean; mono?: boolean; label: string;
  onToggle: (value: string) => void; onOnly?: (value: string) => void;
}) {
  const { t, locale } = useI18n();
  const id = useId();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const listRef = useRef<HTMLUListElement>(null);
  const q = query.trim().toLowerCase();
  const shown = q ? options.filter((o) => `${o.label ?? ""} ${o.value}`.toLowerCase().includes(q)) : options;
  const cur = Math.min(active, Math.max(0, shown.length - 1));

  const move = (i: number) => {
    const next = Math.max(0, Math.min(shown.length - 1, i));
    setActive(next);
    listRef.current?.querySelector<HTMLElement>(`[data-i="${next}"]`)?.scrollIntoView({ block: "nearest" });
  };
  const onKey = (e: KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); move(cur + 1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); move(cur - 1); }
    else if (e.key === "Home") { e.preventDefault(); move(0); }
    else if (e.key === "End") { e.preventDefault(); move(shown.length - 1); }
    else if ((e.key === "Enter" || (e.key === " " && !query)) && shown[cur]) { e.preventDefault(); onToggle(shown[cur].value); }
  };

  return (
    <div onKeyDown={onKey}>
      {options.length > SEARCH_ABOVE ? (
        <div className="relative border-b border-line p-2">
          <Search className="pointer-events-none absolute left-4 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-3" />
          <input autoFocus value={query} onChange={(e) => { setQuery(e.target.value); setActive(0); }}
            placeholder={t("filters.searchValue")} aria-label={t("filters.searchValue")} role="combobox" aria-expanded
            aria-controls={`${id}-list`} aria-activedescendant={shown[cur] ? `${id}-${cur}` : undefined}
            className="h-8 w-full rounded-lg border border-line bg-panel-2/60 pl-7 pr-2 text-xs outline-none focus:border-accent/60" />
        </div>
      ) : null}
      <ul ref={listRef} id={`${id}-list`} role="listbox" aria-label={label} aria-multiselectable={multi || undefined}
        autoFocus={options.length <= SEARCH_ABOVE} aria-activedescendant={shown[cur] ? `${id}-${cur}` : undefined}
        tabIndex={options.length > SEARCH_ABOVE ? -1 : 0} className="max-h-72 overflow-y-auto p-1 outline-none">
        {shown.map((o, i) => {
          const on = selected.includes(o.value);
          return (
            <li key={o.value} id={`${id}-${i}`} data-i={i} role="option" aria-selected={on}
              onMouseEnter={() => setActive(i)} onClick={() => onToggle(o.value)}
              className={cn("group flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-xs",
                i === cur ? "bg-panel-2 text-fg" : "text-fg-2", o.count === 0 && !on && "opacity-50")}>
              <span className={cn("flex h-4 w-4 shrink-0 items-center justify-center rounded border",
                multi ? "rounded" : "rounded-full", on ? "border-accent bg-accent text-white" : "border-line-strong")}>
                {on && <Check className="h-3 w-3" />}
              </span>
              {o.icon}
              <span className={cn("min-w-0 flex-1 truncate", mono && "font-mono")} title={o.hint ?? o.label ?? o.value}>{o.label ?? o.value}</span>
              {multi && onOnly && (
                <button type="button" onClick={(e) => { e.stopPropagation(); onOnly(o.value); }}
                  className="hidden shrink-0 text-2xs text-accent hover:underline group-hover:inline">{t("filters.only")}</button>
              )}
              {o.count !== undefined && <span className="shrink-0 font-mono text-2xs tabular-nums text-fg-3">{fmtNumber(o.count, locale)}</span>}
            </li>
          );
        })}
        {!shown.length && <li className="px-2 py-3 text-center text-xs text-fg-3">{t("filters.noValue")}</li>}
      </ul>
    </div>
  );
}
