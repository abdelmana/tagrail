/** Typed API client: fetch + bearer token + single-flight refresh. */

const BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, "") ?? "";
const STORE_KEY = "tw.session";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

type Session = { access: string; refresh: string };

let session: Session | null = (() => {
  try {
    return JSON.parse(localStorage.getItem(STORE_KEY) ?? "null") as Session | null;
  } catch {
    return null;
  }
})();

const listeners = new Set<() => void>();

export const tokens = {
  get: () => session,
  set(s: Session | null) {
    session = s;
    if (s) localStorage.setItem(STORE_KEY, JSON.stringify(s));
    else localStorage.removeItem(STORE_KEY);
    listeners.forEach((l) => l());
  },
  subscribe(l: () => void) {
    listeners.add(l);
    return () => listeners.delete(l);
  },
};

let refreshing: Promise<"ok" | "invalid" | "error"> | null = null;

async function refresh(): Promise<"ok" | "invalid" | "error"> {
  if (!session?.refresh) return "invalid";
  refreshing ??= fetch(`${BASE}/api/auth/refresh`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: session.refresh }),
  })
    .then(async (r) => {
      if (r.status === 401 || r.status === 403) return "invalid" as const;
      if (!r.ok) return "error" as const;
      const d = (await r.json()) as TokenResponse;
      tokens.set({ access: d.access_token, refresh: d.refresh_token });
      return "ok" as const;
    })
    .catch(() => "error" as const)
    .finally(() => {
      refreshing = null;
    });
  return refreshing;
}

function errorMessage(body: unknown, status: number): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d)) return d.map((e) => (e as { msg?: string }).msg ?? JSON.stringify(e)).join(" · ");
    if (d && typeof d === "object" && "message" in d) return String((d as { message: unknown }).message);
  }
  return `HTTP ${status}`;
}

type Query = Record<string, string | number | boolean | string[] | undefined | null>;

function qs(q?: Query): string {
  if (!q) return "";
  const p = new URLSearchParams();
  Object.entries(q).forEach(([k, v]) => {
    if (Array.isArray(v)) v.filter(Boolean).forEach((x) => p.append(k, x));
    else if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  });
  const s = p.toString();
  return s ? `?${s}` : "";
}

async function raw(method: string, path: string, body?: unknown, query?: Query, retry = true, signal?: AbortSignal): Promise<Response> {
  const headers: Record<string, string> = {};
  if (session?.access) headers.Authorization = `Bearer ${session.access}`;
  let payload: BodyInit | undefined;
  if (body instanceof FormData) payload = body;
  else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  const res = await fetch(`${BASE}${path}${qs(query)}`, { method, headers, body: payload, signal });
  if (res.status === 401 && retry && session?.refresh && !/^\/api\/auth\/(login|refresh|oidc)/.test(path)) {
    const outcome = await refresh();
    if (outcome === "ok") return raw(method, path, body, query, false, signal);
    if (outcome === "invalid") tokens.set(null);
  }
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    throw new ApiError(res.status, errorMessage(data, res.status));
  }
  return res;
}

async function request<T>(method: string, path: string, body?: unknown, query?: Query): Promise<T> {
  const res = await raw(method, path, body, query);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

const get = <T,>(p: string, q?: Query) => request<T>("GET", p, undefined, q);
const post = <T,>(p: string, b?: unknown, q?: Query) => request<T>("POST", p, b ?? {}, q);
const put = <T,>(p: string, b?: unknown) => request<T>("PUT", p, b ?? {});
const del = <T,>(p: string) => request<T>("DELETE", p);

export async function download(path: string, query?: Query, filename = "export.csv"): Promise<void> {
  const res = await raw("GET", path, undefined, query);
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Server-Sent Events over fetch (keeps the bearer token out of URLs). Resolves when the stream ends. */
export async function streamSSE(
  method: "GET" | "POST",
  path: string,
  onEvent: (event: string, data: unknown) => void,
  opts: { body?: unknown; query?: Query; signal?: AbortSignal } = {},
): Promise<void> {
  const res = await raw(method, path, method === "POST" ? (opts.body ?? {}) : undefined, opts.query, true, opts.signal);
  const reader = res.body?.getReader();
  if (!reader) return;
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx: number;
    while ((idx = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      let event = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ")) data.push(line.slice(6));
      }
      if (!data.length) continue;
      try {
        onEvent(event, JSON.parse(data.join("\n")));
      } catch {
        onEvent(event, data.join("\n"));
      }
    }
  }
}

// ── Types ──────────────────────────────────────────────────────────────────

export type Severity = "low" | "medium" | "high" | "critical";
export type ValueType = "enum" | "free" | "regex" | "email" | "url" | "number" | "date" | "uuid";
export type CasePolicy = "exact" | "lower" | "upper" | "insensitive";
export type RuleKind = "requires" | "equals" | "forbidden_value" | "conditional_values";
export type ProposalStatus = "pending" | "approved" | "applied" | "rejected" | "failed" | "rolled_back" | "superseded";
export type AgentMode = "observe" | "propose" | "autopilot";

export interface Permission { id: string; resource: string; action: string; label: string; key: string }
export interface Role { id: string; name: string; label: string; description: string; is_system: boolean; permissions: Permission[] }
export interface User {
  id: string; email: string; username: string; full_name: string; is_active: boolean; is_superuser: boolean;
  auth_provider: string; idp_provider?: string | null; roles: Role[]; created_at: string; last_login_at?: string | null;
}
export interface TokenResponse { access_token: string; refresh_token: string; expires_in: number; user: User }

export type Enforcement = "strict" | "presence" | "info";
export interface Dimension {
  id: string; key: string; label: string; description: string; required: boolean; severity: Severity;
  value_type: ValueType; pattern: string | null; case_policy: CasePolicy; aliases: string[]; applies_to: string[];
  default_value: string | null; derive_from: string | null; parent_key: string | null; ai_hint: string;
  sort_order: number; is_active: boolean; value_count: number; ignored_values: string[]; sensitive: boolean;
  enforcement: Enforcement;
}
export type DimensionInput = Omit<Dimension, "id" | "value_count" | "ignored_values"> & { ignored_values?: string[] };
export interface AllowedValue {
  id: string; value: string; label: string; description: string; parent: string | null; aliases: string[];
  metadata: Record<string, unknown>; is_active: boolean; source: string;
}
export interface Rule {
  id: string; name: string; description: string; kind: RuleKind; severity: Severity;
  config: Record<string, unknown>; applies_to: string[]; is_active: boolean;
}
export type RuleInput = Omit<Rule, "id">;
export interface Taxonomy { version: string; dimensions: Dimension[]; rules: Rule[] }
export interface Template { id: string; name: string; description: string; dimensions: string[]; rules: number }
export type ValueImportStatus = "draft" | "applied" | "discarded" | "reverted";
export type ImportItemStatus = "new" | "same" | "variant" | "conflict" | "fill" | "inactive" | "invalid";
export type ImportDecision = "create" | "alias" | "update" | "reactivate" | "skip";
export type ImportField = "label" | "description" | "parent" | "aliases";
export type ImportRole = "value" | "label" | "parent" | "description" | "aliases";
export interface ImportTransforms { collapse_spaces: boolean; case: "keep" | "lower" | "upper"; split: string; strip_prefix: string; strip_suffix: string; extract: string }
export interface ImportAiPlan {
  explanation: string; confidence: number; warnings: string[]; table: number;
  mapping: Record<ImportRole, number | null>; transforms: ImportTransforms; columns: Partial<Record<ImportRole, string>>;
  previous?: boolean; // copied from the connector's last validated draft
}
export interface ImportStats { total: number; status: Partial<Record<ImportItemStatus, number>>; decision: Partial<Record<ImportDecision, number>>; updates: number; warnings: number }
export interface ImportStructure {
  table: number; as_list: boolean; header: boolean; mapping: Record<ImportRole, number | null>; confidence: Partial<Record<ImportRole, number>>;
  transforms: ImportTransforms; tables: { name: string; count: number; columns: number }[]; format: "csv" | "json" | "list" | null;
  delimiter: string | null; encoding: string | null; columns: string[]; rows: string[][]; row_count: number;
  sample: { value: string; status: ImportItemStatus; usage: number }[]; ai?: ImportAiPlan;
}
export interface ValueImport {
  id: string; status: ValueImportStatus; source_kind: "paste" | "file" | "connector"; source_name: string;
  connector_id: string | null; stats: ImportStats;
  dimension: { id: string; key: string; label: string; value_type: ValueType; case_policy: CasePolicy; pattern: string | null; parent_key: string | null; sensitive: boolean };
  created_by: string; applied_by: string | null; created_at: string | null; applied_at: string | null; reverted_at: string | null;
  result: { created: number; aliases: number; updates: number; reactivated: number; stale: number } | null;
  structure?: ImportStructure;
}
export interface ImportItem {
  key: string; value: string; label: string; description: string; parent: string; aliases: string[]; rows: number[];
  status: ImportItemStatus; decision: ImportDecision; choices: ImportDecision[]; target: string | null;
  existing: { label: string; description: string; parent: string; aliases: string[]; is_active: boolean } | null;
  fields: Partial<Record<ImportField, "fill" | "conflict">>; update_fields: ImportField[]; reason: string | null; warnings: string[];
  usage: number;
}

export interface Connector {
  id: string; name: string; dimension_id: string; dimension_key: string | null; url: string; has_headers: boolean;
  items_path: string; value_field: string; label_field: string | null; parent_field: string | null;
  enabled: boolean; verify_tls: boolean; last_sync_at: string | null;
  last_status: "success" | "failed" | "draft" | "up_to_date" | null; last_message: string | null; mapping_saved: boolean;
  draft_id: string | null; schedule_cron: string | null; next_run_at: string | null;
  method: "GET" | "POST"; body: string; auth: ConnectorAuth & { has_secret: boolean };
}
export interface ConnectorAuth {
  kind: "none" | "oauth_client_credentials"; token_url: string | null; client_id: string | null; scope: string | null;
  client_auth: "basic" | "body";
}
export type ConnectorAuthInput = ConnectorAuth & { client_secret?: string | null };
export type ConnectorSync = { ok: true; import_id: string; reused: boolean; stats: ImportStats } | { ok: false; error: string };
export type ConnectorTest = { ok: true; tables: { name: string; rows: number; columns: string[] }[] } | { ok: false; error: string };
export interface ConnectorInput {
  name: string; dimension_id: string; url: string; headers?: Record<string, string> | null; items_path: string;
  value_field: string; label_field?: string | null; parent_field?: string | null; enabled: boolean;
  verify_tls: boolean; method: "GET" | "POST"; body?: string | null; auth?: ConnectorAuthInput; schedule_cron?: string | null;
}

export interface Violation {
  code: string; key: string; severity: Severity; message: string; current?: string; expected?: string[];
  fix?: string; fix_kind?: string; rule?: string;
}
export type SuggestionSource = "rule" | "neighbour" | "ai" | "manual" | "skill";
export interface Evidence { level: string; group?: string; value?: string; count?: number; total?: number; text?: string }
export interface Change {
  op: "set" | "remove"; key: string; from: string | null; to: string | null; reason: string;
  confidence: number; source: SuggestionSource; kind?: string; evidence?: Evidence[];
}
export interface Evaluation { compliant: boolean; score: number; violations: Violation[]; fixes: Change[] }

export type ManagedBy = "iac" | "manual";
export interface Resource {
  id: string; arn: string; account_id: string | null; account_name: string | null; aws_account_id: string | null;
  region: string; service: string; resource_type: string; resource_id: string; name: string;
  tags: Record<string, string>; compliant: boolean; score: number; violations: Violation[]; warnings: Violation[];
  managed_by: ManagedBy | null; iac_tool: string | null; iac_source: string | null;
  first_seen_at: string | null; last_seen_at: string | null; status_changed_at: string | null; deleted_at: string | null;
  waived: boolean; waiver_reason: string | null; waiver_until: string | null; waiver_by: string | null;
  waiver_origin?: "tagrail" | "user" | null; waiver_cause?: string | null;
  last_actor: string | null; last_actor_tool: string | null;
}
export interface ResourceEvent {
  id: string; kind: string; at: string; actor: string | null; actor_source: string | null; tool: string | null;
  detail: Record<string, unknown>; scan_id: string | null; before: Record<string, string> | null;
  after: Record<string, string> | null;
  resource?: Pick<Resource, "id" | "arn" | "name" | "resource_type" | "account_id" | "region" | "compliant">;
}
export type ProposalSource = SuggestionSource | "hybrid" | "regression_revert";
export type RevertStatus = "ok" | "invalid_before" | "conflict" | "superseded" | "deleted" | "waived" | "no_change";
export interface RevertItem {
  event_id: string; at: string | null; status: RevertStatus; actor: string | null; tool: string | null; reason: string | null;
  resource: { id: string; name: string; arn: string; resource_type: string; region: string; account_name: string };
  changes: { key: string; from: string | null; to: string; valid: boolean; current: string | null }[];
}
export type RestoreState = "pending" | "restored" | "conflict" | "failed" | "rolled_back";
/** Restore status of a regression in the lists, plus the outcome of its latest restore proposal. */
export interface RevertInfo { revertable: boolean; revert_status: RevertStatus; restore: { proposal_id: string; state: RestoreState } | null }
export type RegressionStatus = "open" | "closed";
export type CloseCause = "fixed" | "remediated" | "rescored" | "deleted";
export type Closer = "agent" | "tagrail_user" | "iac" | "console" | "script" | "other" | "pending" | "unknown" | "taxonomy" | "deletion";
/** Analyses › Regressions row: an open or closed regression, with who / how it was closed. */
export interface RegressionRow extends ResourceEvent, RevertInfo {
  status: RegressionStatus; account_name: string | null; days: number | null;
  closed_at: string | null; close_cause: CloseCause | null; reopened_count: number;
  closure: { at: string; cause: CloseCause; closer: Closer; event_id: string | null; actor: string | null; tool: string | null;
    scan_id: string | null; source: string | null } | null;
  badges: { partial: boolean; waived: boolean; reopened: number; recurrent: number; stale: boolean };
}
export interface RegressionQuery extends ReportScope {
  days: number; status: "all" | RegressionStatus; cause?: string; closer?: string; actor?: string; scan_id?: string;
}
export interface RegressionSummary {
  days: number; open: number; open_over_30d: number; open_waived: number; open_stale: number; new: number; closed: number;
  closed_by_cause: Record<CloseCause, number>; by_closer: Record<Closer, number>; corrected: number;
  mttr_hours_median: number | null; mttr_hours_mean: number | null;
  share: { tagrail: number | null; owners: number | null; unknown: number | null };
}
export interface RevertPreview { items: RevertItem[]; will_apply: number; needs_approval: boolean; can_apply: boolean }
export interface Proposal {
  id: string; resource_id: string; arn: string; source: ProposalSource; status: ProposalStatus;
  changes: Change[]; confidence: number; rationale: string; created_at: string; created_by: string;
  decided_by: string | null; decided_at: string | null; applied_by: string | null; applied_at: string | null;
  error: string | null; agent_run_id: string | null; job_id?: string | null; meta?: { model?: string | null };
  resource?: (Pick<Resource, "id" | "name" | "arn" | "resource_type" | "region" | "account_name" | "score" | "compliant" | "tags"
    | "managed_by" | "iac_tool" | "iac_source" | "deleted_at" | "waived"> & { gone_reason?: string | null }) | null;
}
export interface Facet { value: string; count: number; label?: string }
export interface Facets {
  accounts: Facet[]; regions: Facet[]; services: Facet[]; resource_types: Facet[]; dimensions: string[]; managed_by?: Facet[];
  violated_keys?: Facet[];
}
export interface Page<T> { total: number; items: T[] }

export interface Scan {
  id: string; trigger: string; status: "running" | "success" | "partial" | "failed"; triggered_by: string | null;
  started_at: string; finished_at: string | null; total: number; compliant: number; non_compliant: number;
  score: number; compliance_rate: number | null; regressions: number; fixed: number; discovered: number;
  by_account: Record<string, { name: string; total: number; compliant: number; score: number }>;
  by_service: Record<string, { total: number; compliant: number }>;
  by_dimension: Record<string, { missing: number; invalid: number }>;
  errors: { account: string | null; region: string | null; error: string }[];
  progress: ScanProgressLite; taxonomy_version: string | null; account_ids?: string[];
  /** "targeted" when the scan covered only some of the enabled accounts (an agent on one account). */
  scope_kind?: "full" | "targeted"; scope_accounts?: { id: string; name: string }[];
  /** Resources gone since the previous scan (list / detail endpoints only). */
  deleted?: number;
  /** Regressions closed by an event of this scan; still open ones in its scope (detail only). */
  regressions_closed?: number; regressions_open?: number;
}
export type ScanChangeKind = "discovered" | "deleted";
export interface ScanChangeGroup {
  resource_type: string; count: number; discovered: number; deleted: number; non_compliant: number; rotation: boolean;
  accounts: { id: string; name: string; count: number }[];
}
export interface ScanChangeItem {
  event_id: string; resource_id: string; name: string; resource_type: string; account: string; region: string;
  compliant: boolean; violations: string[];
}
export interface ScanChanges { kind: ScanChangeKind; total: number; groups: ScanChangeGroup[]; items: ScanChangeItem[] }
export const COMPARE_KINDS = [
  "discovered", "deleted", "regression", "fixed", "rescored", "tags_changed", "ephemeral", "resolved_in_window", "remediated", "rolled_back",
] as const;
export type CompareKind = (typeof COMPARE_KINDS)[number];
/** Kinds listable in the drill drawer: compare kinds + state events (flow only). */
export type CompareDrillKind = CompareKind | "reappeared" | "excluded" | "waived" | "waiver_lifted";
export type CompareCounts = Record<CompareKind, number>;
export type CascadeKind =
  | "discovered" | "deleted" | "regression" | "fixed" | "remediated" | "rolled_back" | "rescored" | "tags_changed"
  | "reappeared" | "excluded" | "waivers" | "accounts_in" | "accounts_out" | "other";
export interface CascadeStep { kind: CascadeKind; events: number; d_total: number; d_compliant: number; d_rate: number }
/** Compliance rate A → B; Σ steps.d_rate = b.rate − a.rate exactly (rates in %, contributions in points). */
export interface Cascade {
  a: { total: number; compliant: number; rate: number }; b: { total: number; compliant: number; rate: number }; steps: CascadeStep[];
}
export interface CompareSnapshot { total: number; compliant: number; non_compliant: number; score: number | null; rate: number | null }
export interface CompareAccount {
  id: string; name: string; a: CompareSnapshot; b: CompareSnapshot; flow: CompareCounts; net: CompareCounts;
  /** Fleet basis: the scans used for this account in A and B. */
  scan_a?: { id: string; started_at: string }; scan_b?: { id: string; started_at: string }; not_rescanned?: boolean; stale?: boolean;
  cascade?: Cascade | null;
}
export interface CompareBreakdown {
  by_type: (CompareCounts & { resource_type: string; rotation: boolean })[];
  by_dimension: { key: string; regression: number; resolved: number; discovered: number }[];
}
export type CompareBasis = "fleet" | "scans";
/** Scans basis: `from` / `to` scan ids. Fleet basis: fleet state at `at_from` / `at_to` (ISO, empty = now / B - 1 day). */
export interface CompareWindow { basis: CompareBasis; from?: string; to?: string; at_from?: string; at_to?: string }
export interface ScanCompare {
  basis?: CompareBasis; at_from?: string; at_to?: string;
  from: ScanBrief | null; to: ScanBrief | null; empty: boolean;
  scope?: { accounts: number; partial_overlap: boolean; only_a: string[]; only_b: string[]; not_rescanned?: string[]; stale?: string[] };
  totals?: { a: CompareSnapshot; b: CompareSnapshot };
  flow?: CompareCounts; net?: CompareCounts; by_account?: CompareAccount[]; scans_in_window?: number;
  breakdown?: CompareBreakdown;
  cascade?: Cascade | null;
}
export interface CompareItem {
  event_id: string; kind: string; at: string | null; resource_id: string; name: string; resource_type: string; account: string;
  region: string; compliant: boolean; deleted: boolean; actor: string | null; tool: string | null; reason: string | null;
  removed_keys: string[]; changed_keys: string[]; violations: string[];
  dimensions: { key: string; before: string | null; after: string | null }[];
  revertable?: boolean; revert_status?: RevertStatus; restore?: RevertInfo["restore"];  // regressions only
}
export interface CompareItemsQuery extends CompareWindow {
  kind: CompareDrillKind; net?: boolean; account_id?: string; resource_type?: string; dimension?: string; actor?: string;
  offset?: number; limit?: number;
}
export type ScanStatus = Scan["status"];
export type ScanPhaseKey = "prepare" | "collect" | "persist" | "attribute" | "finalize";
export type LaneState = "q" | "r" | "d" | "e" | "s";
export interface ScanActivity { key: string; account?: string; region?: string; page?: number; done?: number; total?: number }
export interface ScanProgressLite {
  v?: number; percent?: number; eta_s?: number | null; phase?: ScanPhaseKey | null; elapsed_s?: number; updated_at?: string;
  done?: number; total?: number; resources?: number; activity?: ScanActivity;
}
export interface ScanPhase {
  status: "pending" | "running" | "done" | "skipped"; duration_s?: number;
  pages?: number; items?: number; done?: number; total?: number; resources?: number; found?: number;
}
/** [regionIdx, tagsState, tagsPages, tagsItems, tagsExpected, linksState, linksPages, linksItems, linksExpected, errorCause] */
export type ScanCell = [number, LaneState, number, number, number | null, LaneState, number, number, number | null, string | null];
export interface ScanAccountProgress {
  id: string; name: string; masked_id: string; status: "queued" | "collecting" | "persisting" | "done" | "partial" | "failed";
  started_at: string | null; finished_at: string | null; resources: number; regressions: number; error: string | null;
  persist_done: number; persist_total: number; inventory_source: string; cells: ScanCell[];
}
export interface ScanFeedItem {
  seq: number; at: string; kind: string; level: "info" | "ok" | "warn" | "bad";
  account?: string; region?: string | null; cause?: string; n?: number; d?: number | null; s?: number; status?: string;
  resource?: string | null; resource_id?: string; actor?: string; tool?: string; dimension?: string | null;
  examples?: { resource_id: string; name: string; dimension: string | null; before: string | null; after: string | null }[];
}
export interface ScanProgressFull extends ScanProgressLite {
  status?: string; eta_basis?: "history" | "rate" | "blend" | "none"; calibrating?: boolean; rate_items_s?: number; seq?: number;
  phases?: Record<ScanPhaseKey, ScanPhase>;
  counters?: {
    accounts_total: number; accounts_done: number; accounts_failed: number; regions_total: number; regions_done: number;
    regions_failed: number; pages: number; items_raw: number; excluded: number; resources: number; compliant: number;
    score_provisional: number | null; regressions: number; fixed: number; discovered: number; deleted: number; errors: number;
  };
  regions?: string[]; accounts?: ScanAccountProgress[];
  errors?: { cause: string; account: string | null; region: string | null; message: string }[];
  feed?: ScanFeedItem[];
}
export interface ScanBrief {
  id: string; status: ScanStatus; trigger: string; triggered_by: string | null; started_at: string; finished_at: string | null;
  total: number; score: number; regressions: number; errors: number; progress: ScanProgressLite;
}
export interface ScanDetail extends Omit<Scan, "progress"> {
  progress: ScanProgressFull; previous: ScanBrief | null;
  top_regressions: { event_id: string; resource_id: string; name: string; resource_type: string; account: string;
    dimension: string | null; before: string | null; after: string | null; actor: string | null; tool: string | null }[];
}
export interface ScanLive {
  id: string; status: ScanStatus; trigger: string; triggered_by: string | null; started_at: string; finished_at: string | null;
  progress: ScanProgressFull;
}
export interface Kpis {
  total: number; compliant: number; non_compliant: number; compliance_rate: number | null; score: number | null; waived: number;
  auto_waived?: number; compliance_rate_with_auto?: number | null; score_with_auto?: number | null;
}
export interface FleetFreshness {
  accounts: number; covered: number; stale_hours: number;
  oldest: { account_id: string; name: string; at: string } | null;
  stale: { account_id: string; name: string; at: string }[]; never: { account_id: string; name: string }[];
}
export interface Overview {
  kpis: Kpis; last_scan: Scan | null; running_scan: Scan | null; regressions_7d: number; fixed_7d: number;
  fleet?: FleetFreshness;
  pending_proposals: number; approved_proposals: number; applied_7d: number; accounts: number;
  filters?: ReportScope;
  facets?: { accounts: Facet[]; resource_types: Facet[] };
  tolerated?: number;
  iac?: Record<"iac" | "manual" | "unknown", { total: number; compliant: number; rate: number | null }> & { tools: { tool: string; count: number }[] };
  top_violations: { key: string; count: number }[];
  by_account: { account_id: string; name: string; aws_account_id: string | null; total: number; compliant: number; rate: number | null }[];
  by_service: { service: string; total: number; compliant: number; rate: number | null }[];
  recent_agent_runs: { id: string; agent_id: string; status: string; summary: string; started_at: string }[];
}
export interface TrendPoint {
  date: string; score: number; total: number; compliant: number; compliance_rate: number | null;
  regressions: number | null; fixed: number | null; remediated?: number; iac_rate?: number | null;
  /** Whole-fleet series: accounts holding a scan at that day / enabled accounts. */
  coverage?: { covered: number; accounts: number };
}
export type TrendMetric = "rate" | "score" | "iac";
export interface AccountTrend {
  account_id: string; name: string; aws_account_id: string | null;
  rate: (number | null)[]; score: (number | null)[]; iac: (number | null)[];
  last: { date: string; total: number; compliant: number; rate: number | null; score: number; iac: number | null } | null;
  delta_7d: (Record<TrendMetric, number | null> & { vs: string }) | null;
}
export interface AccountTrends { dates: string[]; accounts: AccountTrend[] }
export interface ReportScope { account_id?: string | null; resource_type?: string | null }
export type BreakdownBy = "type" | "service" | "account" | "tag" | "iac";
export interface BreakdownItem {
  key: string; label: string; total?: number; compliant?: number; non_compliant?: number; rate?: number | null;
  count?: number; share?: number | null; missing?: number; invalid?: number;
}
export interface Breakdown { by: BreakdownBy; date: string | null; total: number; available: boolean; scoped?: boolean; items: BreakdownItem[] }
export interface AttributionBoard {
  actors: { actor: string; count: number; tools: Record<string, number> }[];
  tools: { tool: string; count: number }[]; mttr_hours: number | null; open_regressions: number;
}
export interface CloudTrailEvent {
  event_name: string; event_time: string; actor: string; actor_arn: string | null; tool: string;
  source_ip: string | null; changed_keys: string[]; is_tag_change: boolean; is_creation: boolean;
}
export interface LiveAttribution {
  last_tag_change: CloudTrailEvent | null; creator: CloudTrailEvent | null; events: CloudTrailEvent[]; error?: string;
}

export interface RunOverrides {
  mode?: AgentMode; target_keys?: string[]; min_confidence?: number; max_changes_per_run?: number;
  dry_run?: boolean; allow_overwrite?: boolean; skip_scan?: boolean;
}
export interface RunParams extends Required<RunOverrides> {
  engine: AgentEngine; account_ids: string[]; resource_types: string[]; protected_keys: string[];
}
export interface ApplyFailureGroup {
  cause: string; action?: string | null; resource_policy?: boolean; resource_type: string; count: number;
  handled?: Partial<Record<"removed" | "waived", number>>; sample?: string;
  items?: { proposal_id: string; resource_id: string | null; name: string; arn: string; error: string }[];
}
export interface RunProgress {
  phase?: "scan" | "analyse" | "propose" | "apply" | "report";
  analyse?: { findings?: number; skills?: SkillStats[] };
  propose?: { job_id?: string; total?: number };
  apply?: { total?: number; done?: number; applied?: number; failed?: number; held?: number; dry_run?: boolean;
    held_by?: Partial<Record<"ai" | "skill_manual" | "autopilot_paused" | "four_eyes" | "below_threshold" | "overwrite" | "other", number>>;
    failed_by?: ApplyFailureGroup[]; autopilot_paused?: boolean; access_denied?: AccessDeniedTrip[] | AccessDeniedTrip | null; guards?: ApplyGuards };
}
export interface AgentRun {
  id: string; agent_id: string; trigger: string; triggered_by: string | null; status: "running" | "success" | "failed";
  started_at: string; finished_at: string | null; scan_id: string | null; findings: number; proposals_created: number;
  auto_applied: number; failed: number; summary: string;
  steps: { at: string; step: string; status: string; message: string; job_id?: string; tokens?: number; saved?: number;
    stages?: Record<string, number> }[];
  params?: Partial<RunParams>; progress?: RunProgress;
  live?: { scan: { status: string; done?: number; total?: number; resources?: number } | null; job: AIJob | null };
}
export interface RunPreview {
  resources: number; will_process: number; by_key: { key: string; count: number }[]; all_keys?: { key: string; count: number }[]; params: RunParams;
}
export type AgentEngine = "rules" | "neighbour" | "full";
export interface Agent {
  id: string; name: string; description: string; enabled: boolean; mode: AgentMode; schedule_cron: string | null;
  account_ids: string[]; resource_types: string[]; use_ai: boolean; engine: AgentEngine; token_budget: number;
  min_confidence: number; max_changes_per_run: number;
  protected_keys: string[]; target_keys: string[]; allow_overwrite: boolean; dry_run: boolean; notify: boolean; last_run_at: string | null;
  created_by: string | null; running: boolean; last_run: AgentRun | null; skills?: number;
}
export type AgentInput = Omit<Agent, "id" | "last_run_at" | "created_by" | "running" | "last_run" | "skills">;

export type RoomState = "working" | "waiting" | "error" | "sleeping" | "disabled";
export type RoomActivity = "scanning" | "thinking" | "applying" | "reporting";
export interface RoomStep { at: string; step: string; status: string; message: string }
export interface RoomJob {
  id: string; status: string; processed: number; total: number; stages: Record<string, number>;
  confidence: Partial<Record<"high" | "medium" | "low", number>>; proposals: number;
  tokens_in: number; tokens_out: number; tokens_saved: number; notes: { kind: string; count?: number; reason?: string; status?: string }[];
}
export interface RoomRun {
  id: string; status: "running" | "success" | "failed"; trigger: string; triggered_by: string | null;
  started_at: string; finished_at: string | null; duration_s: number | null; phase?: RunProgress["phase"]; progress: RunProgress;
  params: { mode?: AgentMode; engine?: AgentEngine; min_confidence?: number; target_keys?: string[]; dry_run?: boolean };
  findings: number; proposals_created: number; auto_applied: number; failed: number; summary: string; scan_run_id: string | null;
  scan: { status: string; percent?: number; phase?: string } | null; ai_job: RoomJob | null;
}
export interface RoomRunBrief {
  id: string; status: string; trigger: string; started_at: string; duration_s: number | null; findings: number;
  proposals_created: number; auto_applied: number; failed: number; job_id: string | null;
}
export interface RoomAgent {
  id: string; name: string; description: string; enabled: boolean; mode: AgentMode; engine: AgentEngine;
  schedule_cron: string | null; target_keys: string[]; min_confidence: number; token_budget: number; skills: number; accounts: number;
  skill_names: string[]; hired_at: string | null; hired_by: string | null;
  state: RoomState; activity: RoomActivity | null; next_run_at: string | null; last_run_at: string | null;
  run: RoomRun | null; steps_tail: RoomStep[]; history: RoomRunBrief[];
  usage_7d: { day: string; input: number; output: number; saved: number }[];
}
export interface Room {
  server_time: string; agents: RoomAgent[];
  feed: (RoomStep & { agent_id: string; agent: string; run_id: string })[];
  ai: { enabled: boolean; budget: number; used: number; remaining: number };
}

export type TracePhase = "scan" | "analyse" | "local" | "llm" | "validate" | "proposal" | "apply";
export type SpanStatus = "ok" | "rejected" | "failed" | "skipped" | "none";
export interface TraceSpan {
  seq: number; phase: TracePhase; name: string; status: SpanStatus; resource_id: string | null; batch: number | null;
  at: string; duration_ms: number | null; tokens_in: number; tokens_out: number; data: Record<string, unknown>;
}
export interface TracePhaseSummary {
  phase: TracePhase; count: number; start: string; end: string; busy_ms: number; tokens: number; statuses: Partial<Record<SpanStatus, number>>;
}
export interface TraceSummary {
  available: boolean; spans: number; llm_calls: number; repairs: number; rejected: number; tokens_in: number; tokens_out: number;
  tool_calls: number; tools: { name: string; count: number }[]; start: string; end: string; duration_ms: number; phases: TracePhaseSummary[];
}
export interface TracePage {
  summary: TraceSummary; total?: number; items?: TraceSpan[]; resources?: Record<string, { name: string; type: string }>;
}
export type TraceOutcome = "rule" | "skill" | "neighbour" | "ai" | "none" | "rejected" | "applied" | "failed" | "held";
export interface TraceResource {
  resource_id: string; name: string; type: string | null; sources: string[]; proposal: boolean; rejected: boolean;
  apply: "applied" | "failed" | "held" | null; confidence: number | null; changes: number; unresolved: string[];
}
export interface TracePath {
  resource: { id: string; name: string; type: string; region: string; account: string | null; tags: Record<string, string>; compliant: boolean } | null;
  spans: TraceSpan[];
}

export interface WaiverReason { reason: string; count: number; types?: { type: string; count: number }[] }
export interface WaiverSummary {
  total: number; tagrail: number; user: number; reasons: WaiverReason[];
  accounts: { account_id: string; name: string; count: number }[];
  types: { resource_type: string; service: string; count: number; tagrail: number; user: number; accounts: number;
    reasons: WaiverReason[]; distinct_reasons: number }[];
  causes: { cause: string; count: number; retryable: boolean }[]; review_days: number;
}
export interface WaiverLiftScope { cause: string; account_id?: string; resource_type?: string }
export interface WaiverLiftPreview {
  cause: string; total: number; limit: number; retryable: boolean;
  accounts: { account_id: string; name: string; count: number }[]; types: { type: string; count: number }[];
}

export interface OutOfScope {
  excluded: {
    total: number; measured_accounts: number; accounts: number; as_of: string | null;
    items: { pattern: string; kind: "type" | "arn" | "not_found" | "config_deleted" | "no_type"; reason: string; count: number; accounts: number;
      types: { type: string; count: number }[]; distinct_types: number }[];
  };
  waived: { total: number; tagrail: number; user: number; reasons: WaiverReason[]; types: { resource_type: string; count: number }[] };
}

export type PlanKind = "tag" | "fix" | "proposals" | "waive" | "unwaive" | "revert";
export type PlanStatus = "draft" | "applying" | "done" | "proposed" | "cancelled" | "expired";
export interface PlanChange {
  op: "set" | "remove"; key: string; from: string | null; to: string | null; overwrite?: boolean; source?: string;
  confidence?: number; evidence?: string[];
}
export interface PlanItem {
  resource_id: string; name: string; type: string; region: string; account: string; changes: PlanChange[];
  proposal_id?: string; source?: string; confidence?: number; own?: boolean; waiver_reason?: string | null;
  event_id?: string; regression_at?: string | null; actor?: string | null;
}
export interface CopilotPlan {
  id: string; kind: PlanKind; status: PlanStatus; title: string; created_by: string; created_at: string; expires_at: string;
  four_eyes: boolean; max: number; confirm_above: number; job: Job | null; items: PlanItem[];
  summary: {
    scope: string[]; matched: number; resources: number; changes: number; overwrites: number; skipped: Record<string, number>;
    skipped_samples?: Record<string, string[]>; groups: { key: string; op: string; from: string | null; to: string | null; count: number }[];
    by_source?: Record<string, number>; note?: string | null; own?: number; reason?: string; reasons?: Record<string, number>;
    waived_excluded?: number; invalid?: number;
  };
  result: { mode?: "apply" | "propose"; excluded?: number; proposals?: number; stale?: number; resources?: number;
    four_eyes_skipped?: number; closed?: number; job_status?: string };
}

export type SkillField = "tag" | "name" | "resource_type" | "service" | "region" | "account" | "arn";
export type SkillOp = "exists" | "missing" | "empty" | "not_empty" | "equals" | "not_equals" | "in" | "not_in"
  | "matches" | "not_matches" | "contains" | "starts_with" | "ends_with" | "glob";
export interface SkillCondition { field: SkillField; key?: string; op: SkillOp; value?: string; values?: string[]; ignore_case?: boolean }
export interface SkillFix {
  op?: "set" | "remove"; key: string; source?: "const" | "tag" | "name" | "name_token" | "account_token" | "template"; value?: string; source_key?: string;
  pattern?: string; group?: number; template?: string; mapping?: { from: string; to: string }[]; default?: string;
  transform?: "none" | "lower" | "upper"; last_resort?: boolean;
}
export interface SkillSpec {
  scope: SkillCondition[]; checks: SkillCondition[]; fixes: SkillFix[]; severity: Severity; message: string;
  confidence: number; ai_guidance: string;
}
export type SkillOrigin = "skill" | "neighbour" | "ai" | "none";
export interface SkillExample {
  resource_id: string; name: string; resource_type: string; account: string; failed?: string[]; origin?: SkillOrigin;
  open_keys?: string[]; changes: { op: "set" | "remove"; key: string; from: string | null; to: string | null; source?: string }[];
  fallback?: { key: string; to: string | null }[];
}
export interface SkillStats {
  skill_id: string; name: string; in_scope: number; matched: number; violated: number; fixable: number; unresolved: number;
  fallback?: number; by_origin?: Record<SkillOrigin, number>; ai_default?: number; pipeline_sampled?: boolean;
  examples: SkillExample[];
}
export interface ChatMsg { role: "user" | "assistant"; content: string }
export interface AgentSkill {
  id: string; agent_id: string; name: string; description: string; spec: SkillSpec; enabled: boolean; auto_apply: boolean;
  chat: ChatMsg[]; stats: Partial<SkillStats>; created_by: string | null; created_at: string; updated_at: string;
}
export interface SkillInput {
  name: string; description: string; spec: SkillSpec; enabled: boolean; auto_apply: boolean; chat: ChatMsg[];
}
export interface SkillAssistResult {
  status: "question" | "draft"; reply: string; draft: { name: string; spec: SkillSpec } | null; errors: string[];
  preview: SkillStats | null; usage: TokenUsage; assumptions?: string[];
}

export interface Account {
  id: string; name: string; type: "access_key" | "local_profile" | "assume_role"; region: string; is_default: boolean;
  access_key_id: string | null; profile_name: string | null; role_arn: string | null; source_type: "local_profile" | "access_key";
  external_id: string | null; session_name: string; ssl_verify: boolean; aws_account_id: string | null;
  scan_regions: string; inventory_source: "tagging_api" | "config"; environment_hint: string | null; enabled: boolean;
  write_enabled: boolean; last_scan_at: string | null; created_at: string; updated_at: string;
}
export type AccountInput = Partial<Omit<Account, "id" | "aws_account_id" | "write_enabled" | "last_scan_at" | "created_at" | "updated_at">> & {
  secret_access_key?: string;
};

export type RemediationFilters = {
  source?: string; search?: string; min_confidence?: number; job_id?: string; account_id?: string; tag_key?: string; tag_value?: string;
};
export interface LatestAnalysis {
  id: string; finished_at: string | null; created_by: string; agent: string | null; engine: string; use_ai: boolean;
  status: string; total: number; proposals_created: number; superseded: number;
  accounts: { id: string; name: string }[]; resource_types: string[]; keys: string[];
  region: string; service: string; search: string; min_confidence: number | null; skills: string[];
  pending: number; pending_other: number;
}
export interface ApplyAllPreview {
  total: number; will_apply: number; limit: number; low_confidence: number; min_confidence: number; status: string;
  by_account: { account_id: string; name: string; count: number }[]; by_source: Record<string, number>;
}
export interface ApplyLiveItem {
  at: string; resource_id: string | null; name: string; resource_type: string; account: string;
  status: "applied" | "failed"; cause?: string; action?: string | null; handled?: string | null; error?: string;
}
export interface ApplyGuards {
  apply_denied_min_attempts: number; apply_denied_max_rate_pct: number; apply_max_connection_errors: number;
  workers?: number; max_parallel?: number; sqlite_capped?: boolean;  // mass rollback only
}
/** Guards in force for a run; runs recorded before they became configurable used the defaults. */
export const guardsOf = (g?: ApplyGuards | null): ApplyGuards =>
  g ?? { apply_denied_min_attempts: 10, apply_denied_max_rate_pct: 50, apply_max_connection_errors: 3 };
export interface AccessDeniedTrip { account?: string; denied: number; attempted: number; error: string }
/** AccessDenied breaker, per account; runs recorded by older versions hold a single trip shared by every account. */
export const accessDeniedTrips = (v: AccessDeniedTrip | AccessDeniedTrip[] | null | undefined): AccessDeniedTrip[] =>
  Array.isArray(v) ? v : v ? [v] : [];
export interface ApplyLive {
  total: number; done: number; applied: number; failed: number; skipped: number; started_at: string;
  rate_per_min: number; eta_s: number | null; cancelled: boolean; unreachable?: number; aborted?: { account: string; error: string }[];
  read_only?: string[]; access_denied?: AccessDeniedTrip[] | AccessDeniedTrip; guards?: ApplyGuards;
  accounts: Record<string, { id: string; name: string; total: number; done: number; applied: number; failed: number; skipped: number }>;
  causes: { cause: string; action: string | null; resource_policy: boolean; count: number; handled: number; types: Record<string, number>; sample: string }[];
  recent: ApplyLiveItem[];
}
export type CampaignType = "job" | "agent_run" | "rollback";
export interface Campaign {
  type: CampaignType; id: string; label: string; actor: string | null; started_at: string | null; finished_at: string | null;
  status: string; applied: number; rolled_back: number; failed: number; total: number; linked: boolean;
  scope: Record<string, unknown> | null; agent_id?: string;
}
export const EVIDENCE_LEVELS = ["stack", "prefix3", "prefix2", "group", "name", "linked", "skill", "ai"] as const;
export type EvidenceLevel = (typeof EVIDENCE_LEVELS)[number];
export interface RollbackScope {
  job_id?: string; agent_run_id?: string; source?: string; evidence?: EvidenceLevel[]; account_id?: string;
  applied_by?: string; applied_from?: string; applied_to?: string; search?: string;
}
export type RollbackStatus = "ok" | "drift" | "read_only" | "deleted";
export type ErrorGroupBy = "cause" | "account" | "type";
export type ErrorStatus = "open" | "resolved" | "all";
export interface ErrorFilter {
  cause?: string; action?: string; account_id?: string; resource_type?: string; status?: ErrorStatus; days?: number;
}
export interface ErrorGroup {
  key: string; cause: string | null; action: string | null; account_id: string | null; account_name: string | null;
  resource_type: string | null; policy: string | null; open: number; resolved: number; retryable: number;
  resources: number; accounts: number; last_at: string; types: { type: string; count: number }[]; causes: Record<string, number>;
}
export interface ErrorGroups {
  items: ErrorGroup[];
  kpi: { open: number; resources: number; accounts: number; resolved_30d: number; by_cause: Record<string, number> };
}
export interface AwsError {
  id: string; at: string; cause: string; action: string | null; policy: string | null; principal: string | null;
  handled: string | null; status: "open" | "succeeded" | "superseded" | "deleted"; resolved_at: string | null;
  account_id: string | null; account_name: string; aws_account_id: string | null; region: string | null;
  resource_type: string | null; resource_id: string | null; name: string | null; arn: string | null;
  proposal_id: string | null; proposal_status: string | null; source: string | null; error: string;
  changes: { op: "set" | "remove"; key: string; from: string | null; to: string | null }[];
  waived: boolean; waiver_by: string | null;
}
export interface ErrorFix {
  kind: string; cause?: string; policy?: string | null; count: number; principals: string[]; role_known?: boolean;
  accounts: string[]; regions?: string[]; policy_arns?: string[]; keys?: number; boundary?: boolean;
  snippets: { id: string; lang: "json" | "shell" | "text"; code: string }[];
}
export interface RetryPreview {
  will_retry: number; total: number; limit: number; waived: number; token: string; needs_approval: boolean;
  can_apply: boolean; excluded: Partial<Record<"not_retryable" | "deleted" | "read_only" | "human_waiver" | "stale", number>>;
  by_account: { account_id: string; name: string; count: number }[];
}

export interface RollbackPreview {
  scope: "job" | "agent_run" | "filter"; token: string; total: number; will_rollback: number; limit: number;
  by_status: Partial<Record<RollbackStatus, number>>; by_account: { account_id: string; name: string; count: number }[];
  by_evidence: Partial<Record<EvidenceLevel, number>>;
  sample: {
    proposal_id: string; status: RollbackStatus; source: string; applied_at: string | null; applied_by: string | null;
    resource: { id: string; name: string; arn: string; resource_type: string; account_name: string };
    changes: { key: string; current: string | null; restore: string | null }[];
  }[];
}
export interface Job {
  id: string; kind: string; status: "running" | "success" | "failed"; progress: number; total: number;
  message: string; result: Record<string, unknown> & Partial<ApplyLive>; created_by: string | null; created_at: string; finished_at: string | null;
  cancelling?: boolean;
}
export interface PlatformSettings {
  organization_name: string; excluded_types: string[]; excluded_arn_patterns: string[]; ignored_tag_prefixes: string[];
  exclusion_reasons?: Record<string, string>;
  retention_days: number; max_parallel_accounts: number; attribution_enabled: boolean; attribution_max_per_scan: number;
  four_eyes: boolean; scan_cron: string | null; scheduler_timezone?: string; hidden_resources?: number; config_relationships?: boolean;
  autopilot_paused?: boolean; autopilot_paused_by?: string | null; autopilot_paused_at?: string | null;
  apply_denied_min_attempts?: number; apply_denied_max_rate_pct?: number; apply_max_connection_errors?: number;
  rollback_sqlite_workers?: number; rollback_preview_per_minute?: number; sqlite?: boolean;
  empty_values: string[]; copilot_protected_keys?: string[]; iac_rules: IacRule[]; iac_default_rules?: IacRule[]; iac?: IacPreview; reevaluated?: ReevaluateResult;
}
export interface AIConfig {
  enabled: boolean; account_id: string | null; region: string; model_id: string; max_tokens: number;
  job_token_budget: number; daily_token_budget: number;
}
export interface AIStatus {
  enabled: boolean; model_id: string | null; region: string | null; daily_token_budget: number; job_token_budget: number;
  used_today: number; remaining_today: number;
}
export interface TokenUsage { input: number; output: number; cache_read?: number; cache_write?: number }
export interface Suggestion {
  key: string; value: string | null; current: string | null; confidence: number; source: SuggestionSource; kind: string;
  op: "set" | "remove"; evidence: Evidence[]; reason: string;
}
export type AIJobStatus = "running" | "success" | "cancelled" | "budget" | "failed";
export interface AIJob {
  id: string; status: AIJobStatus; scope: Record<string, unknown>; use_ai: boolean; total: number; processed: number;
  stages: { rule: number; neighbour: number; ai: number; none: number; ai_batches: number; ai_batches_total: number };
  suggestions: number; confidence: { high: number; medium: number; low: number }; proposals_created: number;
  token_budget: number; tokens_in: number; tokens_out: number; tokens_saved: number; ai_skipped: number;
  log: { at: string; kind: string; [k: string]: unknown }[]; error: string | null; created_by: string;
  started_at: string; updated_at: string; finished_at: string | null;
}
export interface AIEstimate {
  resources: number; local_keys: number; ai_resources: number; ai_keys: number; tokens_estimate: number; sampled: boolean;
  ai_enabled: boolean; job_token_budget: number; remaining_today: number;
}
export interface JobScope {
  resource_ids?: string[]; filter?: Record<string, string | string[]>; use_ai: boolean; token_budget?: number; lang: "fr" | "en";
}
export interface AIUsageReport {
  days: { date: string; input: number; output: number; cache_read: number; saved: number }[];
  by_feature: { feature: string; tokens: number; calls: number }[];
}
export interface Guardrails {
  tools: { name: string; description: string; read_only: boolean }[]; aws_write_tools: string[];
  sensitive_dimensions: string[]; masking: string[];
}
export interface ValueDraft { value: string; description: string; confidence: number; alias_of: string | null }
export interface FormatDraft {
  pattern: string; case_policy: CasePolicy; explanation: string; usage: TokenUsage;
  preview: { resources_pass: number; resources_fail: number; distinct_fail: number; samples_fail: { value: string; count: number }[] };
}
export interface Channel {
  id: string; name: string; kind: "slack" | "teams" | "webhook"; events: string[]; enabled: boolean; created_at: string | null;
}
export interface IdentityConfig {
  oidc_enabled: boolean; oidc_provider_name: string | null; oidc_issuer: string | null; oidc_client_id: string | null;
  oidc_client_secret?: string; oidc_client_secret_set?: boolean; oidc_scopes: string | null; oidc_redirect_uri: string | null;
  oidc_role_claim: string | null; oidc_admin_group: string | null; oidc_operator_group: string | null;
  oidc_auditor_group: string | null; oidc_default_role: string | null; ldap_enabled: boolean; ldap_url: string | null;
  ldap_bind_dn: string | null; ldap_bind_password?: string; ldap_bind_password_set?: boolean; ldap_base_dn: string | null;
  ldap_user_filter: string | null; ldap_group_base_dn: string | null; ldap_admin_group: string | null;
  ldap_operator_group: string | null; ldap_auditor_group: string | null;
}
export interface AuditEvent {
  id: string; at: string; actor: string; action: string; target_type: string | null; target_id: string | null;
  detail: Record<string, unknown>; ip: string | null;
}
export interface DiscoverResult {
  resources: number;
  keys: { key: string; count: number; coverage: number; distinct_values: number; mapped_to: string | null;
    top_values: { value: string; count: number }[] }[];
}
export interface ObservedValues {
  key: string; resources_with_key: number; distinct: number; keys_seen: { key: string; count: number }[];
  items: { value: string; count: number; status: "allowed" | "case" | "alias" | "ignored" | "unknown"; maps_to: string | null }[];
}
export interface FormatPreview {
  error: string | null; resources_pass: number; resources_fail: number; distinct_fail: number;
  samples_fail: { value: string; count: number }[];
}
export interface Completeness {
  dimension_id: string; has_description: boolean; format_defined: boolean; values_total: number; values_described: number;
  values_ok: boolean; resources_with_key: number; resources_conform: number; coverage_pct: number | null;
  unknown_distinct: number; score: number;
}
export interface ReevaluateResult {
  dry_run: boolean; total: number; taxonomy_version: string; compliant_before: number; compliant_after: number;
  rate_before: number | null; rate_after: number | null; newly_non_compliant_sample: string[]; newly_compliant: number;
  superseded_proposals?: number;
}
export interface IacRule { key: string; op: "exists" | "equals" | "matches"; value: string; result: ManagedBy; tool: string; source_key: string }
export interface IacPreview { iac: number; manual: number; unknown: number; tools: { tool: string; count: number }[] }

export type ResourceQuery = {
  search?: string; account_id?: string | string[]; region?: string | string[]; service?: string | string[];
  resource_type?: string | string[]; compliant?: boolean; violated_key?: string | string[]; waived?: boolean; sort?: string;
  offset?: number; limit?: number; managed_by?: string | string[];
};

// ── Endpoints ──────────────────────────────────────────────────────────────

export const api = {
  auth: {
    login: (username: string, password: string, ldap = false) =>
      post<TokenResponse>(ldap ? "/api/auth/login/ldap" : "/api/auth/login", { username, password }),
    me: () => get<User>("/api/auth/me"),
    logout: () => post("/api/auth/logout", { refresh_token: tokens.get()?.refresh ?? "" }),
    oidcConfig: () => get<{ enabled: boolean; provider_name: string }>("/api/auth/oidc/config"),
    providers: () => get<{ providers: { id: "local" | "oidc" | "ldap"; name: string; enabled: boolean }[] }>("/api/auth/providers"),
    oidcAuthorize: () => get<{ authorization_url: string; state: string }>("/api/auth/oidc/authorize"),
    oidcCallback: (code: string, state: string) => post<TokenResponse>("/api/auth/oidc/callback", { code, state }),
  },
  publicInfo: () => get<{ organization_name: string; app_version: string }>("/api/settings/public"),

  taxonomy: {
    get: () => get<Taxonomy>("/api/taxonomy"),
    values: (dimId: string, q: { search?: string; offset?: number; limit?: number; include_inactive?: boolean }) =>
      get<Page<AllowedValue>>(`/api/taxonomy/dimensions/${dimId}/values`, q),
    observed: (dimId: string) => get<ObservedValues>(`/api/taxonomy/dimensions/${dimId}/observed`, { limit: 5000 }),
    observedByKeys: (keys: string[]) => get<ObservedValues>("/api/taxonomy/observed", { keys: keys.join(","), limit: 5000 }),
    formatPreview: (body: { value_type: ValueType; pattern: string | null; case_policy: CasePolicy; keys: string[]; dimension_id?: string; account_id?: string }) =>
      post<FormatPreview>("/api/taxonomy/format/preview", body),
    completeness: () => get<Completeness[]>("/api/taxonomy/completeness"),
    valuesAction: (dimId: string, ids: string[], action: "activate" | "deactivate" | "delete" | "set_parent", parent?: string) =>
      post<{ updated: number }>(`/api/taxonomy/dimensions/${dimId}/values/actions`, { ids, action, parent }),
    createDimension: (d: DimensionInput) => post<Dimension>("/api/taxonomy/dimensions", d),
    updateDimension: (id: string, d: Partial<DimensionInput> & { key: string }) =>
      put<Dimension & { reevaluated?: ReevaluateResult }>(`/api/taxonomy/dimensions/${id}`, d),
    deleteDimension: (id: string) => del(`/api/taxonomy/dimensions/${id}`),
    upsertValues: (dimId: string, items: Partial<AllowedValue>[], mode: "merge" | "replace" = "merge") =>
      post<{ created: number; updated: number; deactivated: number }>(`/api/taxonomy/dimensions/${dimId}/values`, { items, mode }),
    updateValue: (id: string, v: Partial<AllowedValue>) => put<AllowedValue>(`/api/taxonomy/values/${id}`, v),
    deleteValue: (id: string) => del(`/api/taxonomy/values/${id}`),
    createRule: (r: RuleInput) => post<Rule>("/api/taxonomy/rules", r),
    updateRule: (id: string, r: RuleInput) => put<Rule>(`/api/taxonomy/rules/${id}`, r),
    deleteRule: (id: string) => del(`/api/taxonomy/rules/${id}`),
    export: () => get<Record<string, unknown>>("/api/taxonomy/export"),
    import: (payload: unknown, mode: "merge" | "replace") => post<Record<string, number>>("/api/taxonomy/import", { payload, mode }),
    importCsv: (file: File, mode: "merge" | "replace") => {
      const fd = new FormData();
      fd.append("file", file);
      return request<Record<string, unknown>>("POST", "/api/taxonomy/import/csv", fd, { mode });
    },
    templates: () => get<Template[]>("/api/taxonomy/templates"),
    applyTemplate: (id: string) => post<Record<string, number>>(`/api/taxonomy/templates/${id}/apply`),
    evaluate: (resource_type: string, tags: Record<string, string>) =>
      post<Evaluation>("/api/taxonomy/evaluate", { resource_type, tags }),
    discover: () => get<DiscoverResult>("/api/taxonomy/discover"),
    reevaluate: (dry_run: boolean) => post<ReevaluateResult>("/api/taxonomy/reevaluate", undefined, { dry_run }),
    connectors: () => get<Connector[]>("/api/taxonomy/connectors"),
    createConnector: (c: ConnectorInput) => post<Connector>("/api/taxonomy/connectors", c),
    updateConnector: (id: string, c: ConnectorInput) => put<Connector>(`/api/taxonomy/connectors/${id}`, c),
    deleteConnector: (id: string) => del(`/api/taxonomy/connectors/${id}`),
    syncConnector: (id: string) => post<ConnectorSync>(`/api/taxonomy/connectors/${id}/sync`),
    testConnector: (id: string) => post<ConnectorTest>(`/api/taxonomy/connectors/${id}/sync`, undefined, { dry_run: true }),
  },

  valueImports: {
    create: (dimId: string, src: { text?: string; file?: File }) => {
      const fd = new FormData();
      if (src.file) fd.append("file", src.file);
      else fd.append("text", src.text ?? "");
      return request<ValueImport>("POST", `/api/taxonomy/dimensions/${dimId}/imports`, fd);
    },
    list: (q: { dimension_id?: string; status?: ValueImportStatus } = {}) => get<ValueImport[]>("/api/taxonomy/imports", q),
    get: (id: string) => get<ValueImport>(`/api/taxonomy/imports/${id}`),
    items: (id: string, q: { status?: ImportItemStatus; decision?: ImportDecision; q?: string; offset?: number; limit?: number }) =>
      get<Page<ImportItem>>(`/api/taxonomy/imports/${id}/items`, q),
    structure: (id: string, body: Partial<Pick<ImportStructure, "table" | "as_list" | "header" | "mapping" | "transforms">>) =>
      put<ValueImport>(`/api/taxonomy/imports/${id}/structure`, body),
    aiAnalyze: (id: string, lang: "fr" | "en") => post<ValueImport>(`/api/taxonomy/imports/${id}/ai-analyze`, undefined, { lang }),
    decide: (id: string, body: { decision: ImportDecision; keys?: string[]; status?: ImportItemStatus; update_fields?: ImportField[] }) =>
      request<{ changed: number; stats: ImportStats }>("PATCH", `/api/taxonomy/imports/${id}/items`, body),
    apply: (id: string, confirm_updates?: number) => post<ValueImport>(`/api/taxonomy/imports/${id}/apply`, { confirm_updates }),
    discard: (id: string) => post<ValueImport>(`/api/taxonomy/imports/${id}/discard`),
    revert: (id: string) => post<ValueImport & { revert: { deleted: number; kept: string[]; aliases_removed: number; restored: number; deactivated: number } }>(
      `/api/taxonomy/imports/${id}/revert`),
  },

  inventory: {
    list: (q: ResourceQuery) => get<Page<Resource>>("/api/inventory/resources", q),
    facets: (q: ResourceQuery = {}) => get<Facets>("/api/inventory/facets", q),
    get: (id: string) => get<{ resource: Resource; events: ResourceEvent[]; proposals: Proposal[] }>(`/api/inventory/resources/${id}`),
    attribution: (id: string) => post<LiveAttribution>(`/api/inventory/resources/${id}/attribution`),
    refresh: (id: string) => post<Resource>(`/api/inventory/resources/${id}/refresh`),
    waive: (id: string, reason: string, until?: string) => post<Resource>(`/api/inventory/resources/${id}/waive`, { reason, until }),
    unwaive: (id: string) => del<Resource>(`/api/inventory/resources/${id}/waive`),
    waivers: (account_id?: string) => get<WaiverSummary>("/api/inventory/waivers", { account_id }),
    waiverResources: (q: { resource_type: string; account_id?: string; reason?: string; offset?: number; limit?: number }) =>
      get<Page<Resource & { reason_key: string }>>("/api/inventory/waivers/resources", q),
    liftPreview: (scope: WaiverLiftScope) => post<WaiverLiftPreview>("/api/inventory/waivers/lift-preview", scope),
    liftWaivers: (scope: WaiverLiftScope, expected: number) =>
      post<{ lifted: number; proposals_job_id: string | null; proposals_error: string | null }>("/api/inventory/waivers/lift", { ...scope, expected }),
    exportCsv: (q: ResourceQuery) => download("/api/inventory/export.csv", q, "tagrail-inventory.csv"),
  },
  scans: {
    start: (account_ids: string[] = []) => post<Scan>("/api/scans", { account_ids }),
    list: (limit = 30) => get<Scan[]>("/api/scans", { limit }),
    get: (id: string) => get<ScanDetail>(`/api/scans/${id}`),
    changes: (id: string, kind: ScanChangeKind, resource_type?: string, limit = 50) =>
      get<ScanChanges>(`/api/scans/${id}/changes`, { kind, resource_type, limit }),
    compare: (w: CompareWindow, account_id?: string, explain?: boolean) =>
      get<ScanCompare>("/api/scans/compare", { ...w, account_id, explain: explain ? 1 : undefined }),
    compareItems: (q: CompareItemsQuery) =>
      get<{ kind: CompareDrillKind; total: number; offset: number; items: CompareItem[]; actors?: { actor: string | null; n: number }[]; actors_total?: number }>("/api/scans/compare/items", { ...q }),
    active: () => get<{ running: ScanBrief | null; last: ScanBrief | null }>("/api/scans/active"),
    progress: (id: string, since = 0) => get<ScanLive>(`/api/scans/${id}/progress`, { since }),
    estimate: (account_ids: string[] = []) =>
      get<{ accounts: number; regions: number; with_links: boolean; eta_s: number | null }>("/api/scans/estimate", { account_ids: account_ids.join(",") }),
  },
  remediation: {
    list: (q: RemediationFilters & { status?: string; agent_run_id?: string; sort?: string; offset?: number; limit?: number }) =>
      get<Page<Proposal>>("/api/remediation/proposals", q),
    stats: (f: RemediationFilters = {}) =>
      get<{ by_status: Record<string, number>; by_source: Record<string, number>; ai_enabled: boolean }>("/api/remediation/stats", f),
    facets: (status: string, f: RemediationFilters = {}) =>
      get<{ accounts: Facet[]; tag_values: { value: string; count: number; proposed: number }[] }>("/api/remediation/facets", { status, ...f }),
    latestAnalysis: () => get<{ job: LatestAnalysis | null }>("/api/remediation/latest-analysis"),
    applyAllPreview: (body: RemediationFilters & { status: "pending" | "approved" }) =>
      post<ApplyAllPreview>("/api/remediation/apply-all/preview", body),
    applyAll: (body: RemediationFilters & { status: "pending" | "approved" }) => post<{ job: Job }>("/api/remediation/apply-all", body),
    cancelJob: (id: string) => post<Job>(`/api/jobs/${id}/cancel`),
    generate: (body: { resource_ids?: string[]; filter?: Record<string, string>; use_ai: boolean; limit?: number }) =>
      post<{ created?: number; items?: Proposal[]; job?: Job }>("/api/remediation/generate", body),
    manual: (resource_id: string, changes: { op: "set" | "remove"; key: string; to?: string | null; reason?: string }[]) =>
      post<Proposal>("/api/remediation/proposals", { resource_id, changes }),
    edit: (id: string, changes: { op: "set" | "remove"; key: string; to?: string | null }[]) =>
      put<Proposal>(`/api/remediation/proposals/${id}`, { changes }),
    approve: (id: string) => post<Proposal>(`/api/remediation/proposals/${id}/approve`),
    reject: (id: string) => post<Proposal>(`/api/remediation/proposals/${id}/reject`),
    apply: (id: string, approve_first = false) => post<Proposal>(`/api/remediation/proposals/${id}/apply`, undefined, { approve_first }),
    rollback: (id: string) => post<Proposal>(`/api/remediation/proposals/${id}/rollback`),
    bulk: (ids: string[], action: "approve" | "reject" | "apply") =>
      post<{ ok?: number; errors?: { id: string; error: string }[]; job?: Job }>("/api/remediation/bulk", { ids, action }),
    job: (id: string) => get<Job>(`/api/jobs/${id}`),
    campaigns: () => get<{ items: Campaign[] }>("/api/remediation/campaigns"),
    rollbackPreview: (scope: RollbackScope) => post<RollbackPreview>("/api/remediation/rollback/preview", scope),
    rollbackMany: (scope: RollbackScope, expected: number, token: string) =>
      post<{ job: Job }>("/api/remediation/rollback", { ...scope, expected, token }),
    errorGroups: (group_by: ErrorGroupBy, f: ErrorFilter) =>
      get<ErrorGroups>("/api/remediation/errors/groups", { group_by, ...f }),
    errors: (f: ErrorFilter, offset = 0, limit = 50) => get<Page<AwsError>>("/api/remediation/errors", { ...f, offset, limit }),
    errorHistory: (resourceId: string) => get<{ items: AwsError[] }>(`/api/remediation/errors/history/${encodeURIComponent(resourceId)}`),
    errorFix: (f: ErrorFilter) => get<ErrorFix>("/api/remediation/errors/fix", { ...f }),
    errorsCsv: (f: ErrorFilter) => download("/api/remediation/errors/export.csv", { ...f }, "tagrail-aws-errors.csv"),
    retryPreview: (f: ErrorFilter) => post<RetryPreview>("/api/remediation/errors/retry/preview", f),
    retry: (f: ErrorFilter, expected: number, token: string) =>
      post<{ reopened: number; needs_approval: boolean; job: Job | null }>(
        "/api/remediation/errors/retry", { ...f, expected, token }),
    revertPreview: (event_ids: string[]) => post<RevertPreview>("/api/remediation/regressions/revert/preview", { event_ids }),
    revert: (event_ids: string[], apply: boolean, include_invalid = false) =>
      post<{ proposals: string[]; applied: boolean; needs_approval: boolean; skipped: { event_id: string; status: RevertStatus }[]; job: Job | null }>(
        "/api/remediation/regressions/revert", { event_ids, apply, include_invalid }),
  },
  agents: {
    list: () => get<Agent[]>("/api/agents"),
    create: (a: AgentInput) => post<Agent>("/api/agents", a),
    update: (id: string, a: AgentInput) => put<Agent>(`/api/agents/${id}`, a),
    remove: (id: string) => del(`/api/agents/${id}`),
    run: (id: string, overrides?: RunOverrides) => post<AgentRun>(`/api/agents/${id}/run`, overrides ?? {}),
    preview: (id: string, overrides?: RunOverrides) => post<RunPreview>(`/api/agents/${id}/preview`, overrides ?? {}),
    getRun: (runId: string) => get<AgentRun>(`/api/agents/runs/${runId}`),
    runs: (agent_id?: string, limit = 30) => get<AgentRun[]>("/api/agents/runs", { agent_id, limit }),
    room: () => get<Room>("/api/agents/room"),
    trace: (runId: string, q: { phase?: string; status?: string; name?: string; batch?: number; q?: string; offset?: number; limit?: number } = {}) =>
      get<TracePage>(`/api/agents/runs/${runId}/trace`, q),
    traceResources: (runId: string, q: { outcome?: string; q?: string; offset?: number; limit?: number } = {}) =>
      get<{ total: number; counts: Record<TraceOutcome, number>; items: TraceResource[] }>(`/api/agents/runs/${runId}/trace/resources`, q),
    tracePath: (runId: string, resourceId: string) => get<TracePath>(`/api/agents/runs/${runId}/trace/resources/${resourceId}`),
    fire: (id: string) => post<Agent>(`/api/agents/${id}/fire`),
    rehire: (id: string) => post<Agent>(`/api/agents/${id}/rehire`),
    skills: (id: string) => get<AgentSkill[]>(`/api/agents/${id}/skills`),
    createSkill: (id: string, s: SkillInput) => post<AgentSkill>(`/api/agents/${id}/skills`, s),
    updateSkill: (id: string, skillId: string, s: SkillInput) => put<AgentSkill>(`/api/agents/${id}/skills/${skillId}`, s),
    deleteSkill: (id: string, skillId: string) => del(`/api/agents/${id}/skills/${skillId}`),
    previewSkill: (id: string, spec: SkillSpec) => post<{ spec: SkillSpec; preview: SkillStats }>(`/api/agents/${id}/skills/preview`, { spec }),
    assistSkill: (id: string, messages: ChatMsg[], draft: (SkillSpec & { name?: string }) | null, lang: "fr" | "en") =>
      post<SkillAssistResult>(`/api/agents/${id}/skills/assist`, { messages, draft, lang }),
  },
  reports: {
    overview: (scope: ReportScope = {}) => get<Overview>("/api/reports/overview", { ...scope }),
    outOfScope: (account_id?: string) => get<OutOfScope>("/api/reports/out-of-scope", { account_id }),
    trends: (days = 30, scope: ReportScope = {}) => get<TrendPoint[]>("/api/reports/trends", { days, ...scope }),
    accountTrends: (days = 30, resource_type?: string | null) =>
      get<AccountTrends>("/api/reports/trends/accounts", { days, resource_type }),
    breakdown: (by: BreakdownBy, q: ReportScope & { date?: string; violated_key?: string } = {}) =>
      get<Breakdown>("/api/reports/breakdown", { by, ...q }),
    regressions: (days = 30, actor?: string, scope: ReportScope = {}, limit?: number) =>
      get<(ResourceEvent & RevertInfo)[]>("/api/reports/regressions", { days, actor, limit, ...scope }),
    attribution: (days = 30) => get<AttributionBoard>("/api/reports/attribution", { days }),
    lifecycle: (q: RegressionQuery, limit = 500) => get<RegressionRow[]>("/api/reports/regressions", { ...q, limit }),
    regressionSummary: (days: number, scope: ReportScope = {}) =>
      get<RegressionSummary>("/api/reports/regressions/summary", { days, ...scope }),
    regressionsCsv: (q: RegressionQuery) => download("/api/reports/regressions.csv", { ...q }, "tagrail-regressions.csv"),
    complianceXlsx: (q: { account_id: string[]; resource_type: string[]; days: number; lang: string; sheets: string }) =>
      download("/api/reports/compliance.xlsx", q, `tagrail-compliance-${new Date().toISOString().slice(0, 10)}.xlsx`),
  },
  audit: (q: { actor?: string; action?: string; offset?: number; limit?: number }) => get<Page<AuditEvent>>("/api/audit", q),
  accounts: {
    list: () => get<{ accounts: Account[]; total: number }>("/api/accounts"),
    create: (a: AccountInput & { write_enabled?: boolean }) => post<{ account: Account }>("/api/accounts", a),
    update: (id: string, a: AccountInput) => put<{ account: Account }>(`/api/accounts/${id}`, a),
    remove: (id: string) => del(`/api/accounts/${id}`),
    test: (id: string) => post<{ success: boolean; account_id: string; arn: string }>(`/api/accounts/${id}/test`),
    setWriteAccess: (id: string, write_enabled: boolean) => post<{ account: Account }>(`/api/accounts/${id}/write-access`, { write_enabled }),
  },
  users: {
    list: (search?: string) => get<{ users: User[]; total: number }>("/api/users", { search }),
    create: (u: { email: string; username: string; password: string; full_name: string; role: string }) =>
      post<{ user: User }>("/api/users", u),
    update: (id: string, u: Partial<{ email: string; username: string; password: string; full_name: string; is_active: boolean; role: string }>) =>
      put<{ user: User }>(`/api/users/${id}`, u),
    remove: (id: string) => del(`/api/users/${id}`),
    roles: () => get<{ roles: Role[] }>("/api/roles"),
  },
  settings: {
    platform: () => get<PlatformSettings>("/api/settings/platform"),
    savePlatform: (s: PlatformSettings) => put<PlatformSettings>("/api/settings/platform", s),
    setAutopilotPause: (paused: boolean) => post<PlatformSettings>("/api/settings/autopilot-pause", { paused }),
    iacPreview: (rules: IacRule[]) => post<IacPreview>("/api/settings/iac/preview", { rules }),
    ai: () => get<AIConfig>("/api/settings/ai"),
    saveAi: (c: AIConfig) => put<AIConfig>("/api/settings/ai", c),
    testAi: () => post<{ ok: boolean; reply: string; latency_ms: number; model_id: string; usage: TokenUsage }>("/api/settings/ai/test"),
    aiModels: () => get<{ items: { id: string; name: string; kind: "profile" | "model" }[]; error?: string }>("/api/settings/ai/models"),
    channels: () => get<Channel[]>("/api/settings/notifications"),
    createChannel: (c: Partial<Channel> & { url: string }) => post<Channel>("/api/settings/notifications", c),
    updateChannel: (id: string, c: Partial<Channel> & { url?: string }) => put<Channel>(`/api/settings/notifications/${id}`, c),
    deleteChannel: (id: string) => del(`/api/settings/notifications/${id}`),
    testChannel: (id: string) => post<{ ok: boolean }>(`/api/settings/notifications/${id}/test`),
    identity: () => get<IdentityConfig>("/api/settings/identity"),
    saveIdentity: (c: IdentityConfig) => put<IdentityConfig>("/api/settings/identity", c),
  },
  ai: {
    status: () => get<AIStatus>("/api/ai/status"),
    usage: (days = 30) => get<AIUsageReport>("/api/ai/usage", { days }),
    guardrails: () => get<Guardrails>("/api/ai/guardrails"),
    estimate: (scope: JobScope) => post<AIEstimate>("/api/ai/jobs/estimate", scope),
    startJob: (scope: JobScope) => post<AIJob>("/api/ai/jobs", scope),
    jobs: (limit = 20) => get<AIJob[]>("/api/ai/jobs", { limit }),
    activeJob: () => get<AIJob | null>("/api/ai/jobs/active"),
    job: (id: string) => get<AIJob>(`/api/ai/jobs/${id}`),
    cancelJob: (id: string) => post<AIJob>(`/api/ai/jobs/${id}/cancel`),
    createProposal: (resourceId: string, items: Partial<Suggestion>[]) =>
      post<Proposal>(`/api/ai/resources/${resourceId}/proposals`, { items }),
    valueDescriptions: (dimId: string, values: string[], lang: "fr" | "en") =>
      post<{ items: ValueDraft[] }>(`/api/ai/dimensions/${dimId}/value-descriptions`, { values, lang }),
    proposeFormat: (dimId: string, lang: "fr" | "en") => post<FormatDraft>(`/api/ai/dimensions/${dimId}/format`, undefined, { lang }),
    plan: (id: string) => get<CopilotPlan>(`/api/ai/plans/${id}`),
    applyPlan: (id: string, mode: "apply" | "propose", exclude: string[], confirm = "") =>
      post<CopilotPlan>(`/api/ai/plans/${id}/apply`, { mode, exclude, confirm }),
    cancelPlan: (id: string) => post<CopilotPlan>(`/api/ai/plans/${id}/cancel`),
  },
};
