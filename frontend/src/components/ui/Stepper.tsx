import { Check } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "../../lib/cn";

export function Stepper({ steps, current }: { steps: ReactNode[]; current: number }) {
  return (
    <ol className="flex items-center gap-2">
      {steps.map((s, i) => (
        <li key={i} className="flex flex-1 items-center gap-2">
          <span
            className={cn(
              "flex h-7 w-7 shrink-0 items-center justify-center rounded-full border text-xs font-semibold",
              i < current && "border-ok bg-ok/15 text-ok",
              i === current && "border-accent bg-accent/15 text-accent",
              i > current && "border-line-strong text-fg-2",
            )}
          >
            {i < current ? <Check className="h-3.5 w-3.5" /> : i + 1}
          </span>
          <span className={cn("truncate text-sm", i === current ? "font-medium text-fg" : "text-fg-2")}>{s}</span>
          {i < steps.length - 1 && <span className="h-px flex-1 bg-line" />}
        </li>
      ))}
    </ol>
  );
}
