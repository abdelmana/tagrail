import { cn } from "../../lib/cn";

/** Tiny SVG line (no echarts). A null is a gap, never 0; a lone point is drawn as a dot. Y axis fixed to [min, max]. */
export function Sparkline({ values, label, width = 60, height = 18, min = 0, max = 100, className }: {
  values: (number | null)[]; label: string; width?: number; height?: number; min?: number; max?: number; className?: string;
}) {
  const pad = 1.5;
  const x = (i: number) => (values.length > 1 ? pad + (i * (width - 2 * pad)) / (values.length - 1) : width / 2);
  const y = (v: number) => height - pad - ((Math.min(Math.max(v, min), max) - min) * (height - 2 * pad)) / (max - min || 1);

  // Consecutive non-null points form one segment.
  const segments: [number, number][][] = [];
  let current: [number, number][] = [];
  values.forEach((v, i) => {
    if (v === null) {
      if (current.length) segments.push(current);
      current = [];
    } else current.push([x(i), y(v)]);
  });
  if (current.length) segments.push(current);

  return (
    <svg role="img" aria-label={label} width={width} height={height} viewBox={`0 0 ${width} ${height}`}
      className={cn("shrink-0 overflow-visible text-accent", className)}>
      <title>{label}</title>
      {segments.map((pts, i) => pts.length === 1 ? (
        <circle key={i} cx={pts[0][0]} cy={pts[0][1]} r={1.5} fill="currentColor" />
      ) : (
        <polyline key={i} points={pts.map((p) => p.join(",")).join(" ")} fill="none" stroke="currentColor"
          strokeWidth={1.25} strokeLinejoin="round" strokeLinecap="round" />
      ))}
    </svg>
  );
}
