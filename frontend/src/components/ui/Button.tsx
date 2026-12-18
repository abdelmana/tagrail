import { Loader2 } from "lucide-react";
import type { ButtonHTMLAttributes, ReactNode } from "react";
import { cn } from "../../lib/cn";

type Variant = "primary" | "secondary" | "ghost" | "danger" | "outline" | "ai" | "aiSoft";
type Size = "xs" | "sm" | "md" | "lg";

const variants: Record<Variant, string> = {
  primary:
    "text-white bg-gradient-to-r from-[rgb(var(--accent))] to-[rgb(var(--accent-2))] shadow-glow hover:brightness-110 disabled:shadow-none",
  secondary: "bg-panel-2 text-fg border border-line-strong hover:border-accent/60 hover:bg-panel",
  outline: "border border-line-strong text-fg-2 hover:text-fg hover:border-accent/60",
  ghost: "text-fg-2 hover:text-fg hover:bg-panel-2",
  danger: "bg-bad/10 text-bad border border-bad/30 hover:bg-bad/20",
  ai: "text-white bg-accent-2 shadow-[0_0_22px_-6px_rgb(var(--accent-2)/0.8)] hover:brightness-110 disabled:shadow-none",
  aiSoft: "bg-accent-2/10 text-accent-2 border border-accent-2/35 hover:bg-accent-2/20",
};

const sizes: Record<Size, string> = {
  xs: "h-7 px-2 text-xs gap-1 rounded-md",
  sm: "h-8 px-3 text-xs gap-1.5 rounded-lg",
  md: "h-9 px-4 text-sm gap-2 rounded-lg",
  lg: "h-11 px-6 text-sm gap-2 rounded-xl",
};

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
  loading?: boolean;
  icon?: ReactNode;
}

export function Button({ variant = "secondary", size = "md", loading, icon, className, children, disabled, ...rest }: ButtonProps) {
  return (
    <button
      type="button"
      className={cn(
        "inline-flex shrink-0 select-none items-center justify-center whitespace-nowrap font-medium transition-all duration-150",
        "disabled:cursor-not-allowed disabled:opacity-50 active:scale-[0.98]",
        variants[variant],
        sizes[size],
        className,
      )}
      disabled={disabled || loading}
      {...rest}
    >
      {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : icon}
      {children}
    </button>
  );
}

export function IconButton({ className, ...rest }: ButtonProps) {
  return <Button variant="ghost" size="sm" className={cn("w-8 px-0", className)} {...rest} />;
}
