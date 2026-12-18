import { useIsFetching, useIsMutating } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { cn } from "../../lib/cn";

/** Thin indeterminate bar at the top of the viewport while data loads or an action runs (polling refreshes excluded). */
export function TopProgress() {
  const loading = useIsFetching({ predicate: (q) => q.state.data === undefined && !q.meta?.silent });
  const mutating = useIsMutating();
  const active = loading + mutating > 0;
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const id = window.setTimeout(() => setVisible(active), active ? 120 : 200);
    return () => window.clearTimeout(id);
  }, [active]);

  return (
    <div
      role="progressbar"
      aria-hidden={!visible}
      aria-busy={visible}
      className={cn("pointer-events-none fixed inset-x-0 top-0 z-[60] h-0.5 overflow-hidden transition-opacity duration-300", visible ? "opacity-100" : "opacity-0")}
    >
      <div className="h-full w-full origin-left animate-indeterminate bg-gradient-to-r from-[rgb(var(--accent))] via-[rgb(var(--accent-2))] to-[rgb(var(--accent))] shadow-glow" />
    </div>
  );
}
