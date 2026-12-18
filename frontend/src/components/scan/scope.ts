import type { Scan } from "../../lib/api";

/** Account names of a targeted scan: two at most then "+N"; `full` holds every name (for a title attribute). */
export function scopeNames(s: Pick<Scan, "scope_accounts">): { short: string; full: string } {
  const names = (s.scope_accounts ?? []).map((a) => a.name).filter(Boolean);
  return { short: names.slice(0, 2).join(", ") + (names.length > 2 ? ` +${names.length - 2}` : ""), full: names.join(", ") };
}
