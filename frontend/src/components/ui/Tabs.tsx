import type { ReactNode } from "react";
import { cn } from "../../lib/cn";

export function Tabs<T extends string>({
  value,
  onChange,
  tabs,
  className,
}: {
  value: T;
  onChange: (v: T) => void;
  tabs: { value: T; label: ReactNode; icon?: ReactNode; count?: number; alert?: { tone: "warn" | "bad"; count: number; title: string } }[];
  className?: string;
}) {
  return (
    <div className={cn("flex gap-1 overflow-x-auto border-b border-line", className)} role="tablist">
      {tabs.map((t) => {
        const active = t.value === value;
        return (
          <button
            key={t.value}
            role="tab"
            type="button"
            aria-selected={active}
            onClick={() => onChange(t.value)}
            className={cn(
              "relative flex items-center gap-2 whitespace-nowrap px-3 pb-2.5 pt-1 text-sm font-medium transition",
              active ? "text-fg" : "text-fg-2 hover:text-fg",
            )}
          >
            {t.icon}
            {t.label}
            {t.count !== undefined && (
              <span className={cn("rounded-full px-1.5 text-2xs", active ? "bg-accent/15 text-accent" : "bg-panel-2 text-fg-3")}>{t.count}</span>
            )}
            {t.alert && (
              <span title={t.alert.title} aria-label={t.alert.title} className={cn("rounded-full px-1.5 text-2xs font-semibold", t.alert.tone === "bad" ? "bg-bad/15 text-bad" : "bg-warn/15 text-warn")}>{t.alert.count}</span>
            )}
            {active && <span className="absolute inset-x-2 -bottom-px h-0.5 rounded-full bg-gradient-to-r from-[rgb(var(--accent))] to-[rgb(var(--accent-2))]" />}
          </button>
        );
      })}
    </div>
  );
}
