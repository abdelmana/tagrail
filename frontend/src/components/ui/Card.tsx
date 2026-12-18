import type { HTMLAttributes, ReactNode } from "react";
import { cn } from "../../lib/cn";

export function Card({ className, ...rest }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("glass rounded-2xl shadow-card", className)} {...rest} />;
}

export function CardHeader({
  title,
  subtitle,
  icon,
  actions,
  className,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  icon?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex items-start justify-between gap-3 px-5 pt-4", className)}>
      <div className="flex min-w-0 items-start gap-3">
        {icon && <div className="mt-0.5 text-accent">{icon}</div>}
        <div className="min-w-0">
          <h3 className="truncate font-display text-[15px] font-semibold tracking-tight">{title}</h3>
          {subtitle && <p className="mt-0.5 text-xs text-fg-3">{subtitle}</p>}
        </div>
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  );
}

export function StatCard({
  label,
  value,
  hint,
  icon,
  tone = "accent",
  onClick,
}: {
  label: ReactNode;
  value: ReactNode;
  hint?: ReactNode;
  icon?: ReactNode;
  tone?: "accent" | "ok" | "warn" | "bad" | "info";
  onClick?: () => void;
}) {
  const tones = {
    accent: "text-accent bg-accent/10",
    ok: "text-ok bg-ok/10",
    warn: "text-warn bg-warn/10",
    bad: "text-bad bg-bad/10",
    info: "text-info bg-info/10",
  };
  return (
    <Card
      className={cn("group relative overflow-hidden p-4 transition", onClick && "cursor-pointer hover:border-accent/40")}
      onClick={onClick}
    >
      <div className="flex items-center justify-between">
        <span className="label">{label}</span>
        {icon && <span className={cn("rounded-lg p-1.5", tones[tone])}>{icon}</span>}
      </div>
      <div className="mt-3 font-display text-3xl font-semibold tracking-tight">{value}</div>
      {hint && <div className="mt-1 text-xs text-fg-3">{hint}</div>}
    </Card>
  );
}
