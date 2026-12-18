import type { TFn, TKey } from "../../../../i18n";
import type { SpanStatus, TraceOutcome, TracePhase, TraceSpan } from "../../../../lib/api";
import type { GraphNodeId } from "../../../../lib/room";

export const PHASE_COLOR: Record<TracePhase, string> = {
  scan: "--info", analyse: "--fg-2", local: "--ok", llm: "--accent-2", validate: "--warn", proposal: "--accent", apply: "--ok",
};

export const STATUS_TONE: Record<SpanStatus, "ok" | "warn" | "bad" | "neutral"> = {
  ok: "ok", rejected: "warn", failed: "bad", skipped: "neutral", none: "neutral",
};

export const OUTCOMES: TraceOutcome[] = ["rule", "skill", "neighbour", "ai", "none", "rejected", "applied", "held", "failed"];

/** Aggregate graph node → resource filter of the decision paths. */
export const GRAPH_OUTCOME: Partial<Record<GraphNodeId, TraceOutcome | "">> = {
  resources: "", proposals: "", pending: "", rules: "rule", skills: "skill", neighbours: "neighbour", ai: "ai", none: "none",
  applied: "applied", held: "held", failed: "failed",
};

const KNOWN = new Set([
  "rules_evaluate", "rules_deterministic", "skill", "skill_fallback", "neighbours_linked", "neighbours_name", "neighbours_vote",
  "llm_skip", "llm_question", "bedrock_converse", "bedrock_converse_repair", "referential_validate", "proposal_save",
  "scanner_run_scan", "scanner_join", "scanner_skip", "inventory_findings", "skills_evaluate_scope", "autopilot_hold",
  "autopilot_dry_run", "tagger_apply",
]);

/** i18n key describing a tool, null for an unknown one. */
export function toolKey(name: string): TKey | null {
  const k = name.startsWith("skill:") ? "skill" : name.replace(" (repair)", "_repair").replace(/\./g, "_");
  return KNOWN.has(k) ? (`trace.tool.${k}` as TKey) : null;
}

export function fmtMs(ms: number | null | undefined): string {
  if (ms == null) return "—";
  if (ms < 1000) return `${ms} ms`;
  const s = ms / 1000;
  if (s < 60) return `${s.toFixed(s < 10 ? 1 : 0)} s`;
  return `${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, "0")} s`;
}

const pct = (v: unknown) => (typeof v === "number" ? `${Math.round(v * 100)} %` : "");
const str = (v: unknown) => (v == null ? "∅" : String(v));

type T = TFn;

/** One-line, human summary of what a span did (shown on its node / row). */
export function spanSummary(s: TraceSpan, t: T): string {
  const d = s.data as Record<string, unknown>;
  const changes = (d.changes as { key: string; from?: unknown; to?: unknown; op?: string }[] | undefined) ?? [];
  const list = (xs: string[]) => xs.slice(0, 4).join(", ") + (xs.length > 4 ? ` +${xs.length - 4}` : "");
  switch (true) {
    case s.name === "rules.evaluate":
      return list(((d.violations as { key: string; code: string }[]) ?? []).map((v) => `${v.key}: ${v.code}`)) || "✓";
    case s.name === "rules.deterministic" || s.name.startsWith("skill:") || s.name === "proposal.save":
      return list(changes.map((c) => (c.op === "remove" ? `−${c.key}` : `${c.key} = ${str(c.to)}`)))
        || (((d.open_keys as string[]) ?? []).length ? t("trace.sum.open", { keys: (d.open_keys as string[]).join(", ") }) : "")
        || str(d.reason || "∅");
    case s.name.startsWith("neighbours.") || s.name === "skill.fallback":
      return `${str(d.key)} = ${str(d.value ?? (d.candidates ? Object.values(d.candidates as object).join(" / ") : ""))} ${pct(d.confidence)}${d.reason ? ` — ${d.reason}` : ""}`;
    case s.name === "llm.question":
      return list((d.keys as string[]) ?? []);
    case s.name.startsWith("bedrock.converse"):
      return t("trace.sum.batch", { n: Object.keys((d.resources as object) ?? {}).length, a: ((d.answer as unknown[]) ?? []).length });
    case s.name === "referential.validate":
      return `${str(d.key)} = ${str(d.value)} ${pct(d.confidence)}${d.reason ? ` — ${d.reason}` : ""}`;
    case s.name === "llm.skip":
      return `${d.key ? `${d.key}: ` : ""}${str(d.reason)}${d.resources ? ` (${d.resources})` : ""}`;
    case s.name.startsWith("autopilot."):
      return `${d.reason === "dry_run" ? t("trace.tool.autopilot_dry_run") : t(`room.graph.heldBy.${str(d.reason)}` as TKey)} · ${pct(d.confidence)} / ${pct(d.threshold)}`;
    case s.name === "tagger.apply":
      return s.status === "failed" ? `${str(d.cause)} — ${str(d.error)}` : s.status === "ok" ? "✓" : str(s.status);
    case s.name.startsWith("scanner."):
      return d.total != null ? t("trace.sum.scan", { n: Number(d.total), nc: Number(d.non_compliant), r: Number(d.regressions) }) : str(d.reason);
    case s.name === "inventory.findings":
      return `${d.findings}`;
    default:
      return "";
  }
}
