import type { CasePolicy, Dimension, DimensionInput, ValueType } from "../../../lib/api";

export interface FormatPreset {
  id: ValueType;
  example: string;
}

export const FORMAT_PRESETS: FormatPreset[] = [
  { id: "enum", example: "prod, ppd, dev" },
  { id: "free", example: "—" },
  { id: "email", example: "jane.doe@example.com" },
  { id: "url", example: "https://git.example.com/app" },
  { id: "number", example: "4200" },
  { id: "date", example: "2026-10-02" },
  { id: "uuid", example: "3f2b…-9c1d" },
  { id: "regex", example: "^[A-Z]{3}-\\d{4}$" },
];

export const PATTERN_EXAMPLES: { pattern: string; key: "p1" | "p2" | "p3" | "p4" }[] = [
  { pattern: "^[A-Z]{3}-\\d{4}$", key: "p1" },
  { pattern: "^[a-z0-9-]+$", key: "p2" },
  { pattern: "^\\d{6}$", key: "p3" },
  { pattern: "^[A-Z0-9_]+$", key: "p4" },
];

export const CASE_POLICIES: CasePolicy[] = ["exact", "insensitive", "lower", "upper"];

export function toInput(d: Dimension): DimensionInput {
  return {
    key: d.key, label: d.label, description: d.description, required: d.required, severity: d.severity,
    value_type: d.value_type, pattern: d.pattern, case_policy: d.case_policy, aliases: d.aliases,
    applies_to: d.applies_to, default_value: d.default_value, derive_from: d.derive_from, parent_key: d.parent_key,
    ai_hint: d.ai_hint, sort_order: d.sort_order, is_active: d.is_active, ignored_values: d.ignored_values, sensitive: d.sensitive,
    enforcement: d.enforcement ?? "strict",
  };
}
