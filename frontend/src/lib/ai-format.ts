import type { TFn, TKey } from "../i18n";
import type { Evidence } from "./api";

/** Human sentence for one piece of suggestion evidence (neighbour vote or AI note). */
export function evidenceText(e: Evidence, t: TFn): string {
  if (e.level === "ai" || e.level === "skill") return e.text ?? "";
  return t(`ai.ev.${e.level}` as TKey, { group: e.group ?? "", value: e.value ?? "", count: e.count ?? 0, total: e.total ?? 0 });
}
