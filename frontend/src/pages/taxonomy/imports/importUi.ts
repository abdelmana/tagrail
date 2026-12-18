import type { ImportItemStatus, ValueImportStatus } from "../../../lib/api";
import type { Tone } from "../../../lib/tones";

export const ITEM_STATUSES: ImportItemStatus[] = ["new", "variant", "conflict", "fill", "inactive", "same", "invalid"];

export function itemStatusTone(s: ImportItemStatus): Tone {
  return ({ new: "ok", variant: "info", conflict: "warn", fill: "accent", inactive: "neutral", same: "neutral", invalid: "bad" } as const)[s];
}

export function importStatusTone(s: ValueImportStatus): Tone {
  return ({ draft: "accent", applied: "ok", discarded: "neutral", reverted: "warn" } as const)[s];
}
