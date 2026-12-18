import type { DiscoverResult, ObservedValues } from "../../../lib/api";

type Key = DiscoverResult["keys"][number];

const norm = (s: string) => s.toLowerCase().replace(/[^a-z0-9]/g, "");

/** Keys that probably mean the same thing (Env ⊂ Environment, env-name, or ≥ 40% shared top values). */
export function suggestKeyAliases(main: Key, all: Key[]): { key: Key; reason: "name" | "values" }[] {
  const n = norm(main.key);
  const mainValues = new Set(main.top_values.map((v) => v.value.toLowerCase()));
  const out: { key: Key; reason: "name" | "values" }[] = [];
  for (const k of all) {
    if (k.key === main.key || k.mapped_to) continue;
    const m = norm(k.key);
    if (m && n && (m === n || (m.length >= 3 && n.startsWith(m)) || (n.length >= 3 && m.startsWith(n)))) {
      out.push({ key: k, reason: "name" });
      continue;
    }
    const vals = k.top_values.map((v) => v.value.toLowerCase());
    const shared = vals.filter((v) => mainValues.has(v)).length;
    if (vals.length >= 2 && shared / vals.length >= 0.4) out.push({ key: k, reason: "values" });
  }
  return out;
}

export type ObservedItem = ObservedValues["items"][number];

export interface CaseGroup {
  /** Most used spelling, proposed as canonical value. */
  canonical: ObservedItem;
  variants: ObservedItem[];
  total: number;
}

/** Groups unknown observed values by lower-case form; items are expected sorted by count desc. */
export function groupByCase(items: ObservedItem[]): CaseGroup[] {
  const groups = new Map<string, CaseGroup>();
  for (const i of items) {
    const k = i.value.toLowerCase();
    const g = groups.get(k);
    if (g) {
      g.variants.push(i);
      g.total += i.count;
    } else {
      groups.set(k, { canonical: i, variants: [], total: i.count });
    }
  }
  return [...groups.values()].sort((a, b) => b.total - a.total);
}

/** Usage (resources) per allowed value, aliases included. */
export function usageByValue(items: ObservedItem[]): Map<string, number> {
  const m = new Map<string, number>();
  for (const i of items) {
    const target = i.status === "allowed" ? i.value : i.maps_to;
    if (target) m.set(target, (m.get(target) ?? 0) + i.count);
  }
  return m;
}
