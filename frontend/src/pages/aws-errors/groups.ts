import type { ErrorFilter, ErrorGroup, ErrorGroupBy } from "../../lib/api";
import type { Tone } from "../../lib/tones";

export const NONE = "none";
export const NOT_RETRYABLE = new Set(["NotFound", "Unsupported"]);
const CAUSE_TONE: Record<string, Tone> = {
  AccessDenied: "violet", ReadOnly: "warn", AssumeRole: "warn", Network: "warn", NotFound: "neutral", Unsupported: "neutral",
  InvalidState: "info", Throttling: "info", Other: "bad", Unexpected: "bad",
};
export const causeTone = (c: string | null) => CAUSE_TONE[c ?? ""] ?? "neutral";

/** Filter of one group: the page filters plus the grouping key (NONE matches a missing value). */
export function groupFilter(g: ErrorGroup, by: ErrorGroupBy, base: ErrorFilter): ErrorFilter {
  if (by === "account") return { ...base, account_id: g.account_id ?? NONE };
  if (by === "type") return { ...base, resource_type: g.resource_type ?? NONE };
  return { ...base, cause: g.cause ?? "", action: g.action ?? NONE };
}
