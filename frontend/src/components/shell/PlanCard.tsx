import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Ban, CheckCircle2, ChevronDown, ChevronRight, ClipboardList, Clock, ExternalLink, Loader2, RefreshCw, ShieldAlert, XCircle } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useI18n, type TKey } from "../../i18n";
import { api, type CopilotPlan, type PlanItem } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { fmtNumber } from "../../lib/format";
import { useNow } from "../../lib/room";
import { errMsg, useToast } from "../../lib/toast-context";
import { ApplyTracker } from "../../pages/remediation/ApplyAll";
import { SourceBadge } from "../ai/kit";
import { Badge } from "../ui/Badge";
import { Button } from "../ui/Button";
import { Input } from "../ui/Field";
import { ProgressBar } from "../ui/States";

const LIST_MAX = 200;

function groupsOf(items: PlanItem[]) {
  const g = new Map<string, { key: string; op: string; from: string | null; to: string | null; count: number }>();
  for (const it of items) for (const c of it.changes) {
    const k = JSON.stringify([c.key, c.op, c.from, c.to]);
    const cur = g.get(k);
    if (cur) cur.count += 1;
    else g.set(k, { key: c.key, op: c.op, from: c.from, to: c.to, count: 1 });
  }
  return [...g.values()].sort((a, b) => b.count - a.count).slice(0, 12);
}

function missingPerm(plan: CopilotPlan, can: (p: string) => boolean): { apply: string | null; propose: string | null } {
  if (plan.kind === "waive" || plan.kind === "unwaive") {
    const m = can("inventory:waive") ? null : "inventory:waive";
    return { apply: m, propose: m };
  }
  if (plan.kind === "proposals") {
    const m = ["remediation:apply", "remediation:approve"].find((p) => !can(p)) ?? null;
    return { apply: m, propose: m };
  }
  const propose = can("remediation:propose") ? null : "remediation:propose";
  return { propose, apply: propose ?? (["remediation:approve", "remediation:apply"].find((p) => !can(p)) ?? null) };
}

function Outcome({ plan, onTrack }: { plan: CopilotPlan; onTrack: () => void }) {
  const { t, locale } = useI18n();
  const r = plan.result;
  const live = plan.job?.result ?? {};
  if (plan.status === "applying") {
    const total = live.total ?? plan.job?.total ?? 0;
    const done = live.done ?? plan.job?.progress ?? 0;
    return (
      <div className="space-y-2" aria-live="polite">
        <div className="flex items-center justify-between text-xs">
          <span className="inline-flex items-center gap-1.5 text-accent"><Loader2 className="h-3.5 w-3.5 animate-spin" />{t("plan.applying", { done, total })}</span>
          <Button size="xs" variant="ghost" onClick={onTrack}>{t("plan.track")}</Button>
        </div>
        <ProgressBar value={done} max={Math.max(1, total)} />
      </div>
    );
  }
  if (plan.status === "proposed") {
    return (
      <p className="flex items-start gap-1.5 text-xs text-fg-2" aria-live="polite">
        <ClipboardList className="mt-0.5 h-3.5 w-3.5 shrink-0 text-info" />
        <span>{t("plan.proposed", { n: r.proposals ?? 0 })}{r.stale ? ` ${t("plan.stale", { n: r.stale })}` : ""}{" "}
          <Link to="/app/remediation?status=pending" className="text-accent hover:underline">{t("plan.openProposals")}</Link></span>
      </p>
    );
  }
  if (plan.status === "done" && (plan.kind === "waive" || plan.kind === "unwaive")) {
    return <p className="flex items-center gap-1.5 text-xs text-ok"><CheckCircle2 className="h-3.5 w-3.5" />{t(plan.kind === "waive" ? "plan.waived" : "plan.unwaived", { n: r.resources ?? 0 })}</p>;
  }
  if (plan.status === "done") {
    const failed = live.failed ?? 0;
    const applied = live.applied ?? 0;
    return (
      <div className="space-y-1.5 text-xs" aria-live="polite">
        <p className={cn("flex items-center gap-1.5", failed ? "text-warn" : "text-ok")}>
          {failed ? <AlertTriangle className="h-3.5 w-3.5" /> : <CheckCircle2 className="h-3.5 w-3.5" />}
          {failed ? t("plan.partial", { ok: fmtNumber(applied, locale), n: fmtNumber(live.total ?? 0, locale), f: failed }) : t("plan.applied", { n: fmtNumber(applied, locale) })}
        </p>
        {(live.unreachable ?? 0) > 0 && <p className="text-warn">{t("remediation.tracker.unreachable", { n: live.unreachable ?? 0 })}</p>}
        {!!live.causes?.length && (
          <ul className="space-y-0.5 text-2xs text-fg-2">
            {live.causes.slice(0, 4).map((c) => <li key={`${c.cause}-${c.action}`}><span className="font-mono">{c.count} ×</span> {t(`agents.tracker.failCause.${c.cause}` as TKey)}{c.action ? ` (${c.action})` : ""}</li>)}
          </ul>
        )}
        {(r.stale ?? 0) > 0 && <p className="text-2xs text-fg-3">{t("plan.stale", { n: r.stale ?? 0 })}</p>}
        <div className="flex gap-2">
          <Button size="xs" variant="ghost" onClick={onTrack}>{t("plan.details")}</Button>
          <Link to="/app/settings?tab=audit" className="inline-flex items-center gap-1 text-2xs text-fg-3 hover:text-fg"><ExternalLink className="h-3 w-3" />{t("plan.audit")}</Link>
        </div>
      </div>
    );
  }
  return null;
}

/** Plan prepared by the copilot: exact diff, exclusions, and the human decision (validate / proposals only / cancel). */
export function PlanCard({ id, onRegenerate }: { id: string; onRegenerate: (title: string) => void }) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const now = useNow();
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [listOpen, setListOpen] = useState(false);
  const [skipOpen, setSkipOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [tracking, setTracking] = useState(false);
  const [typed, setTyped] = useState("");
  const q = useQuery({
    queryKey: ["copilot-plan", id],
    queryFn: () => api.ai.plan(id),
    refetchInterval: (s) => (s.state.data?.status === "applying" ? 1500 : false),
    meta: { silent: true },
  });
  const plan = q.data;
  const selected = useMemo(() => (plan?.items ?? []).filter((i) => !excluded.has(i.resource_id)), [plan, excluded]);
  const groups = useMemo(() => groupsOf(selected), [selected]);
  const act = useMutation({
    mutationFn: ({ mode, confirm = "" }: { mode: "apply" | "propose"; confirm?: string }) => api.ai.applyPlan(id, mode, [...excluded], confirm),
    onSuccess: (p) => {
      qc.setQueryData(["copilot-plan", id], p);
      qc.invalidateQueries({ queryKey: ["remediation-stats"] });
      qc.invalidateQueries({ queryKey: ["proposals"] });
    },
    onError: (e) => { toast.push(errMsg(e), "bad"); void q.refetch(); },
  });
  const cancel = useMutation({
    mutationFn: () => api.ai.cancelPlan(id),
    onSuccess: (p) => qc.setQueryData(["copilot-plan", id], p),
    onError: (e) => toast.push(errMsg(e), "bad"),
  });

  if (q.isLoading) return <div className="mt-2 rounded-xl border border-line p-3"><Loader2 className="h-4 w-4 animate-spin text-fg-3" /></div>;
  if (!plan) return <p className="mt-2 text-xs text-bad">{t("plan.missing")}</p>;

  const s = plan.summary;
  const draft = plan.status === "draft";
  const changes = selected.reduce((n, i) => n + i.changes.length, 0);
  const overwrites = selected.reduce((n, i) => n + i.changes.filter((c) => c.overwrite).length, 0);
  const removes = selected.reduce((n, i) => n + i.changes.filter((c) => c.op === "remove").length, 0);
  const skipped = Object.values(s.skipped ?? {}).reduce((a, b) => a + b, 0);
  const left = new Date(plan.expires_at).getTime() - now;
  const perm = missingPerm(plan, can);
  const tagLike = plan.kind === "tag" || plan.kind === "fix" || plan.kind === "revert";
  const fourEyes = tagLike && plan.four_eyes;
  const filtered = (plan.items ?? []).filter((i) => !search || i.name.toLowerCase().includes(search.toLowerCase()));
  const mainLabel = plan.kind === "waive" ? t("plan.doWaive", { n: selected.length }) : plan.kind === "unwaive" ? t("plan.doUnwaive", { n: selected.length })
    : t("plan.validate");
  const mainMode: "apply" | "propose" = fourEyes ? "propose" : "apply";
  // Same rule as the server (copilot_plans.confirmation): proposals only writes nothing and needs no confirmation.
  const writes = !tagLike || mainMode === "apply";
  const needsConfirm = writes && (selected.length > plan.confirm_above || overwrites > 0 || removes > 0);
  const expected = String(selected.length);
  const confirmed = !needsConfirm || typed.trim() === expected;
  const mainDisabled = !selected.length || !!(mainMode === "apply" ? perm.apply : perm.propose) || !confirmed;

  return (
    <section role="region" aria-labelledby={`plan-${id}`}
      className={cn("mt-3 rounded-xl border bg-panel/70 p-3 text-fg", draft ? "border-accent-2/40" : "border-line", (plan.status === "cancelled" || plan.status === "expired") && "opacity-60")}>
      <header className="flex items-start gap-2">
        <ClipboardList className="mt-0.5 h-4 w-4 shrink-0 text-accent-2" />
        <div className="min-w-0 flex-1">
          <h4 id={`plan-${id}`} className="text-sm font-semibold leading-tight">{plan.title}</h4>
          <div className="mt-0.5 flex flex-wrap items-center gap-1 text-2xs text-fg-3">
            <Badge tone="violet">{t(`plan.kind.${plan.kind}` as TKey)}</Badge>
            <Badge tone={draft ? "accent" : plan.status === "done" ? "ok" : plan.status === "applying" ? "info" : "neutral"}>{t(`plan.status.${plan.status}` as TKey)}</Badge>
            {draft && left > 0 && (
              <span className="inline-flex items-center gap-0.5" aria-live={left < 300_000 ? "polite" : "off"}>
                <Clock className="h-3 w-3" />{t("plan.expiresIn", { m: Math.max(1, Math.ceil(left / 60_000)) })}
              </span>
            )}
          </div>
        </div>
      </header>

      {draft && <p className="mt-2 rounded-lg bg-accent-2/10 px-2 py-1 text-2xs text-accent-2">{t("plan.nothingYet")}</p>}

      <div className="mt-2 flex flex-wrap gap-1">
        {s.scope.map((c) => <span key={c} className="rounded-full border border-line-strong bg-panel-2 px-2 py-0.5 font-mono text-2xs text-fg-2">{c}</span>)}
      </div>

      <p className="mt-2 text-xs text-fg-2">
        {t("plan.counts", { n: fmtNumber(selected.length, locale), m: fmtNumber(changes, locale), o: overwrites, s: skipped })}
      </p>
      {s.note && <p className="mt-1 text-2xs text-warn">{s.note}</p>}
      {s.by_source && Object.keys(s.by_source).length > 0 && (
        <div className="mt-1 flex flex-wrap gap-1">{Object.entries(s.by_source).map(([k, n]) => <span key={k} className="inline-flex items-center gap-1 text-2xs"><SourceBadge source={k as never} /><span className="font-mono text-fg-3">{n}</span></span>)}</div>
      )}

      {groups.length > 0 && (
        <ul className="mt-2 space-y-0.5 rounded-lg border border-line bg-panel-2/40 p-2 font-mono text-2xs">
          {groups.map((g) => (
            <li key={`${g.key}-${g.from}-${g.to}`} className="flex items-baseline gap-1.5">
              <span className="text-fg">{g.key}</span>
              {g.op === "remove" ? <span className="text-bad">− {g.from ?? "∅"}</span>
                : <><span className="text-fg-3 line-through">{g.from ?? "∅"}</span><span className="text-fg-3">→</span><span className="text-ok">{g.to}</span></>}
              <span className="ml-auto text-fg-3">× {g.count}</span>
            </li>
          ))}
        </ul>
      )}

      {skipped > 0 && (
        <div className="mt-2">
          <button type="button" onClick={() => setSkipOpen((o) => !o)} aria-expanded={skipOpen} className="inline-flex items-center gap-1 text-2xs text-fg-3 hover:text-fg">
            {skipOpen ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}{t("plan.skippedTitle", { n: skipped })}
          </button>
          {skipOpen && (
            <ul className="mt-1 space-y-0.5 pl-4 text-2xs text-fg-2">
              {Object.entries(s.skipped).map(([k, n]) => (
                <li key={k}><span className="font-mono">{n}</span> {t(`plan.skip.${k}` as TKey)}
                  {s.skipped_samples?.[k]?.length ? <span className="text-fg-3"> — {s.skipped_samples[k].join(", ")}</span> : null}</li>
              ))}
            </ul>
          )}
        </div>
      )}

      {plan.items.length > 0 && (
        <div className="mt-2">
          <button type="button" onClick={() => setListOpen((o) => !o)} aria-expanded={listOpen} className="inline-flex items-center gap-1 text-2xs font-medium text-accent hover:underline">
            {listOpen ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}{t("plan.list", { n: plan.items.length })}
          </button>
          {listOpen && (
            <div className="mt-1.5 space-y-1.5">
              {plan.items.length > 8 && <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder={t("plan.search")} aria-label={t("plan.search")} className="py-1 text-xs" />}
              <ul className="max-h-60 space-y-1 overflow-y-auto pr-1">
                {filtered.slice(0, LIST_MAX).map((i) => (
                  <li key={i.resource_id} className="flex items-start gap-2 rounded-lg px-1 py-0.5 hover:bg-panel-2/60">
                    <input type="checkbox" className="mt-0.5 accent-[rgb(var(--accent))]" disabled={!draft} checked={!excluded.has(i.resource_id)}
                      aria-label={i.name} id={`pi-${id}-${i.resource_id}`}
                      onChange={(e) => setExcluded((x) => { const n = new Set(x); if (e.target.checked) n.delete(i.resource_id); else n.add(i.resource_id); return n; })} />
                    <label htmlFor={`pi-${id}-${i.resource_id}`} className="min-w-0 flex-1 cursor-pointer text-2xs">
                      <span className="block truncate font-medium text-fg">{i.name}</span>
                      <span className="block truncate text-fg-3">{i.account} · {i.type}{i.own ? ` · ${t("plan.own")}` : ""}{i.waiver_reason ? ` · ${i.waiver_reason}` : ""}</span>
                      {i.changes.length > 0 && (
                        <span className="block truncate font-mono text-fg-2">
                          {i.changes.map((c) => (c.op === "remove" ? `−${c.key}` : `${c.key}: ${c.from ?? "∅"} → ${c.to}${c.confidence != null && c.confidence < 1 ? ` (${Math.round(c.confidence * 100)}%)` : ""}`)).join(" · ")}
                        </span>
                      )}
                    </label>
                    <Link to={`/app/inventory?resource=${i.resource_id}`} className="mt-0.5 text-fg-3 hover:text-accent" aria-label={t("plan.openResource")}><ExternalLink className="h-3 w-3" /></Link>
                  </li>
                ))}
              </ul>
              {filtered.length > LIST_MAX && <p className="text-2xs text-fg-3">{t("plan.listMore", { n: filtered.length - LIST_MAX })}</p>}
            </div>
          )}
        </div>
      )}

      {draft && (
        <div className="mt-2 space-y-1">
          {overwrites > 0 && <p className="flex items-start gap-1 text-2xs text-warn"><AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />{t("plan.warnOverwrite", { n: overwrites })}</p>}
          {(s.invalid ?? 0) > 0 && <p className="flex items-start gap-1 text-2xs text-warn"><AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />{t("plan.warnInvalid", { n: s.invalid ?? 0 })}</p>}
          {fourEyes && <p className="flex items-start gap-1 text-2xs text-info"><ShieldAlert className="mt-0.5 h-3 w-3 shrink-0" />{t("plan.fourEyes")}</p>}
          {plan.kind === "proposals" && (s.own ?? 0) > 0 && plan.four_eyes && <p className="text-2xs text-info">{t("plan.ownSkipped", { n: s.own ?? 0 })}</p>}
          {(perm.apply && perm.propose) && <p className="flex items-start gap-1 text-2xs text-bad"><Ban className="mt-0.5 h-3 w-3 shrink-0" />{t("plan.noPermission", { perm: perm.propose ?? perm.apply })}</p>}
        </div>
      )}

      {draft && needsConfirm && (
        <div className="mt-2 space-y-1 rounded-lg border border-warn/30 bg-warn/10 p-2">
          <label htmlFor={`plan-confirm-${id}`} className="block text-2xs text-warn">
            {t("plan.confirmText", { n: fmtNumber(selected.length, locale), o: overwrites, r: removes, x: expected })}
          </label>
          <Input id={`plan-confirm-${id}`} value={typed} onChange={(e) => setTyped(e.target.value)} inputMode="numeric" autoComplete="off"
            placeholder={expected} className="py-1 font-mono text-xs" />
        </div>
      )}

      {draft && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Button size="sm" variant="primary" disabled={mainDisabled} loading={act.isPending && act.variables?.mode === mainMode}
            onClick={() => act.mutate({ mode: mainMode, confirm: needsConfirm ? typed.trim() : "" })}>
            {fourEyes ? t("plan.proposeOnly") : mainLabel}
          </Button>
          {tagLike && !fourEyes && (
            <Button size="sm" variant="secondary" disabled={!selected.length || !!perm.propose} loading={act.isPending && act.variables?.mode === "propose"}
              onClick={() => act.mutate({ mode: "propose" })}>{t("plan.proposeOnly")}</Button>
          )}
          <Button size="sm" variant="ghost" icon={<XCircle className="h-3.5 w-3.5" />} loading={cancel.isPending} onClick={() => cancel.mutate()}>{t("plan.cancel")}</Button>
        </div>
      )}

      {plan.status === "expired" && (
        <div className="mt-2 flex items-center gap-2 text-2xs text-fg-3">
          {t("plan.expired")}
          <Button size="xs" variant="ghost" icon={<RefreshCw className="h-3 w-3" />} onClick={() => onRegenerate(`${plan.title} · ${s.scope.join(", ")}`)}>{t("plan.regenerate")}</Button>
        </div>
      )}
      {plan.status === "cancelled" && <p className="mt-2 text-2xs text-fg-3">{t("plan.cancelled")}</p>}
      <div className="mt-2"><Outcome plan={plan} onTrack={() => setTracking(true)} /></div>

      {tracking && plan.job && (
        <ApplyTracker jobId={plan.job.id} onClose={() => setTracking(false)}
          onShowStatus={(st) => { setTracking(false); navigate(`/app/remediation?status=${st}`); }} />
      )}
    </section>
  );
}
