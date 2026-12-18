import { AlertTriangle, Loader2 } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "../../lib/cn";

export function Spinner({ className }: { className?: string }) {
  return <Loader2 className={cn("h-4 w-4 animate-spin text-accent", className)} />;
}

export function Skeleton({ className }: { className?: string }) {
  return (
    <div className={cn("relative overflow-hidden rounded-lg bg-panel-2", className)} aria-hidden>
      <div className="absolute inset-y-0 w-1/3 animate-scan bg-gradient-to-r from-transparent via-accent/10 to-transparent" />
    </div>
  );
}

const ROW_WIDTHS = ["w-11/12", "w-8/12", "w-10/12", "w-7/12", "w-9/12"];

export function LoadingBlock({ rows = 4 }: { rows?: number }) {
  return (
    <div className="space-y-3 p-4" role="status" aria-busy="true">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="flex items-center gap-3" style={{ opacity: 1 - i * (0.5 / rows) }}>
          <Skeleton className="h-8 w-8 shrink-0 rounded-full" />
          <div className="flex-1 space-y-1.5">
            <Skeleton className={cn("h-3", ROW_WIDTHS[i % ROW_WIDTHS.length])} />
            <Skeleton className="h-2.5 w-4/12" />
          </div>
        </div>
      ))}
    </div>
  );
}

/** Keeps current content visible but dimmed while it refreshes, with a small spinner chip. */
export function Busy({ busy, children, className }: { busy: boolean; children: ReactNode; className?: string }) {
  return (
    <div className={cn("relative", className)} aria-busy={busy}>
      <div className={cn("transition-opacity duration-200", busy && "pointer-events-none opacity-50 delay-150")}>{children}</div>
      {busy && (
        <div className="absolute right-3 top-3 z-10 flex animate-fade-in items-center gap-1.5 rounded-full border border-line bg-panel/90 px-2 py-1 shadow-card backdrop-blur">
          <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" />
        </div>
      )}
    </div>
  );
}

export function PageSkeleton() {
  return (
    <div role="status" aria-busy="true" className="animate-fade-in">
      <div className="mb-6 flex items-center gap-3">
        <Skeleton className="h-10 w-10 rounded-xl" />
        <div className="space-y-2">
          <Skeleton className="h-5 w-56" />
          <Skeleton className="h-3 w-80" />
        </div>
      </div>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-24 rounded-2xl" />)}
      </div>
      <Skeleton className="mt-4 h-72 rounded-2xl" />
    </div>
  );
}

export function EmptyState({
  icon,
  title,
  description,
  action,
  className,
}: {
  icon?: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-col items-center justify-center px-6 py-14 text-center", className)}>
      {icon && (
        <div className="mb-4 rounded-2xl border border-line bg-panel-2/60 p-3 text-accent shadow-glow [&>svg]:h-6 [&>svg]:w-6">{icon}</div>
      )}
      <h3 className="font-display text-base font-semibold">{title}</h3>
      {description && <p className="mt-1 max-w-md text-sm text-fg-3">{description}</p>}
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
}

export function ErrorState({ error, onRetry, retryLabel = "Retry" }: { error: unknown; onRetry?: () => void; retryLabel?: string }) {
  return (
    <div className="m-4 flex items-start gap-3 rounded-xl border border-bad/30 bg-bad/5 p-4 text-sm">
      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-bad" />
      <div className="flex-1 text-fg-2">{error instanceof Error ? error.message : String(error)}</div>
      {onRetry && (
        <button type="button" onClick={onRetry} className="text-xs font-medium text-accent hover:underline">
          {retryLabel}
        </button>
      )}
    </div>
  );
}

export function ProgressBar({ value, max, className }: { value: number; max: number; className?: string }) {
  const pct = max > 0 ? Math.min(100, (100 * value) / max) : 0;
  return (
    <div className={cn("h-1.5 w-full overflow-hidden rounded-full bg-panel-2", className)}>
      <div
        className="h-full rounded-full bg-gradient-to-r from-[rgb(var(--accent))] to-[rgb(var(--accent-2))] transition-all duration-500"
        style={{ width: `${pct}%` }}
      />
    </div>
  );
}
