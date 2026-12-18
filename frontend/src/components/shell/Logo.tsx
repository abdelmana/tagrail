import { useId } from "react";
import { cn } from "../../lib/cn";

export function Logo({ className, withText = true }: { className?: string; withText?: boolean }) {
  const id = useId();
  return (
    <span className={cn("inline-flex items-center gap-2.5", className)}>
      <svg viewBox="0 0 64 64" className="h-8 w-8 shrink-0" aria-hidden>
        <defs>
          <linearGradient id={id} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" style={{ stopColor: "rgb(var(--accent))" }} />
          <stop offset="1" style={{ stopColor: "rgb(var(--accent-2))" }} />
          </linearGradient>
        </defs>
        <rect width="64" height="64" rx="16" fill="rgb(var(--panel-2))" />
        <path
          d="M14 30.5V16a2 2 0 0 1 2-2h14.5a4 4 0 0 1 2.83 1.17l15.5 15.5a4 4 0 0 1 0 5.66L34.33 50.83a4 4 0 0 1-5.66 0l-15.5-15.5A4 4 0 0 1 14 30.5Z"
          fill="none"
          stroke={`url(#${id})`}
          strokeWidth="4"
          strokeLinejoin="round"
        />
        <circle cx="23" cy="23" r="3.5" fill={`url(#${id})`} />
        <path d="m27 38 5 5 9-10" fill="none" stroke="rgb(var(--ok))" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      {withText && <span className="font-display text-lg font-semibold tracking-tight">Tagrail</span>}
    </span>
  );
}
