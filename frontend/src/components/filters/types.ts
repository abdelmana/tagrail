import type { ReactNode } from "react";

export type FilterValue = string | string[] | number | null;

export interface FilterOption { value: string; label?: string; count?: number; hint?: string; icon?: ReactNode }

interface BaseField { key: string; label: string; icon?: ReactNode; pinned?: boolean; hidden?: boolean; mono?: boolean }

export type FilterField = BaseField & (
  | { type: "select"; multi?: boolean; options: FilterOption[]; loading?: boolean }
  | { type: "tristate"; options: FilterOption[]; default: string }
  | { type: "range"; min: number; max: number; step: number; presets?: number[]; format: (n: number) => string }
);

export function isActive(field: FilterField, v: FilterValue | undefined): boolean {
  if (field.type === "tristate") return (v ?? field.default) !== field.default;
  if (field.type === "range") return typeof v === "number" && v > field.min;
  return Array.isArray(v) ? v.length > 0 : !!v;
}

export function asList(v: FilterValue | undefined): string[] {
  if (Array.isArray(v)) return v;
  return v === null || v === undefined || v === "" ? [] : [String(v)];
}

export function optionLabel(field: FilterField, value: string): string {
  if (field.type === "range") return value;
  return field.options.find((o) => o.value === value)?.label ?? value;
}
