import { useSyncExternalStore } from "react";

export interface Palette {
  accent: string; accent2: string; ok: string; warn: string; bad: string; info: string;
  fg: string; fg2: string; fg3: string; line: string; panel: string; panel2: string; dark: boolean;
  alpha: (color: string, a: number) => string;
}

function subscribe(cb: () => void): () => void {
  const obs = new MutationObserver(cb);
  obs.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
  return () => obs.disconnect();
}

const isDark = () => document.documentElement.classList.contains("dark");

const cache = new Map<boolean, Palette>();

function read(dark: boolean): Palette {
  const hit = cache.get(dark);
  if (hit) return hit;
  const css = getComputedStyle(document.documentElement);
  const rgb = (name: string) => `rgb(${css.getPropertyValue(`--${name}`).trim().split(/\s+/).join(",")})`;
  const p: Palette = {
    accent: rgb("accent"), accent2: rgb("accent-2"), ok: rgb("ok"), warn: rgb("warn"), bad: rgb("bad"), info: rgb("info"),
    fg: rgb("fg"), fg2: rgb("fg-2"), fg3: rgb("fg-3"), line: rgb("line"), panel: rgb("panel"), panel2: rgb("panel-2"), dark,
    alpha: (color, a) => color.replace("rgb(", "rgba(").replace(")", `,${a})`),
  };
  cache.set(dark, p);
  return p;
}

/** Theme colours (CSS variables) for chart options; re-renders when the light/dark theme flips. */
export function useChartPalette(): Palette {
  const dark = useSyncExternalStore(subscribe, isDark, () => true);
  return read(dark);
}

/** Green → amber → red depending on a 0-100 compliance rate. */
export function rateColor(p: Palette, rate: number | null | undefined): string {
  if (rate == null) return p.fg3;
  return rate >= 90 ? p.ok : rate >= 60 ? p.warn : p.bad;
}
