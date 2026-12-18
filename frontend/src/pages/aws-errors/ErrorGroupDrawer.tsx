import { useQuery } from "@tanstack/react-query";
import { Check, ChevronDown, ChevronRight, Copy, RotateCcw } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Pagination } from "../../components/ui/Layout";
import { Drawer } from "../../components/ui/Modal";
import { ErrorState, LoadingBlock } from "../../components/ui/States";
import { Tabs } from "../../components/ui/Tabs";
import { useI18n, type TKey } from "../../i18n";
import { api, type AwsError, type ErrorFilter, type ErrorGroup, type ErrorGroupBy } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { fmtDate, fmtNumber } from "../../lib/format";
import { GroupTitle } from "./GroupTitle";
import { causeTone, NOT_RETRYABLE } from "./groups";

const PAGE = 50;
const STATUS_TONE = { open: "bad", succeeded: "ok", superseded: "neutral", deleted: "neutral" } as const;

function CopyBlock({ code, label }: { code: string; label: string }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  const copy = () => {
    void navigator.clipboard?.writeText(code).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  };
  return (
    <div className="relative">
      <pre className="max-h-80 overflow-auto rounded-lg bg-panel-2/60 p-3 pr-12 font-mono text-2xs text-fg-2">{code}</pre>
      <button type="button" onClick={copy} aria-label={label} title={label}
        className="absolute right-2 top-2 rounded-md border border-line bg-panel p-1.5 text-fg-3 hover:text-fg">
        {copied ? <Check className="h-3.5 w-3.5 text-ok" /> : <Copy className="h-3.5 w-3.5" />}
      </button>
      <span className="sr-only" aria-live="polite">{copied ? t("awsErrors.fix.copied") : ""}</span>
    </div>
  );
}

function ErrorRow({ e }: { e: AwsError }) {
  const { t, locale } = useI18n();
  const [expanded, setExpanded] = useState(false);
  const history = useQuery({
    queryKey: ["aws-errors", "history", e.resource_id], queryFn: () => api.remediation.errorHistory(e.resource_id!),
    enabled: expanded && !!e.resource_id,
  });
  const others = (history.data?.items ?? []).filter((h) => h.id !== e.id);
  return (
    <li className="py-2.5">
      <button type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)} className="flex w-full items-start gap-2 text-left">
        {expanded ? <ChevronDown className="mt-0.5 h-4 w-4 shrink-0 text-fg-3" /> : <ChevronRight className="mt-0.5 h-4 w-4 shrink-0 text-fg-3" />}
        <span className="min-w-0 flex-1">
          <span className="block truncate font-medium">{e.name || e.arn}</span>
          <span className="block truncate text-2xs text-fg-3">
            {e.resource_type} · {e.account_name || e.aws_account_id} · {e.region} · {fmtDate(e.at, locale)}
          </span>
        </span>
        <span className="flex shrink-0 flex-wrap justify-end gap-1">
          <Badge tone={STATUS_TONE[e.status]}>{t(`awsErrors.rowStatus.${e.status}` as TKey)}</Badge>
          {e.waived && <Badge tone="warn">{e.waiver_by === "tagrail" ? t("awsErrors.waivedTagrail") : t("awsErrors.waivedHuman")}</Badge>}
        </span>
      </button>
      {expanded && (
        <div className="ml-6 mt-2 space-y-3">
          {e.arn && <div className="break-all font-mono text-2xs text-fg-3">{e.arn}</div>}
          <div className="flex flex-wrap gap-1.5 text-2xs text-fg-2">
            <Badge tone={causeTone(e.cause)}>{t(`awsErrors.cause.${e.cause}` as TKey)}</Badge>
            {e.action && <span className="font-mono">{e.action}</span>}
            {e.proposal_status && <span>{t("awsErrors.proposal", { status: t(`proposalStatus.${e.proposal_status}` as TKey) })}</span>}
            {e.handled && <span>· {t(`awsErrors.handled.${e.handled}` as TKey)}</span>}
          </div>
          <div>
            <div className="label mb-1">{t("awsErrors.detail.message")}</div>
            <pre className="whitespace-pre-wrap break-words rounded-lg bg-panel-2/60 p-2.5 font-mono text-2xs text-fg-2">{e.error}</pre>
          </div>
          {e.changes.length > 0 && (
            <div>
              <div className="label mb-1">{t("awsErrors.detail.changes")}</div>
              <ul className="space-y-0.5 font-mono text-2xs">
                {e.changes.map((c, i) => (
                  <li key={`${c.key}-${i}`}>
                    <span className="text-fg">{c.key}</span>: <span className="text-fg-3 line-through">{c.from ?? "∅"}</span>
                    {" → "}<span className={c.op === "remove" ? "text-bad" : "text-ok"}>{c.op === "remove" ? "∅" : c.to}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {e.resource_id && (
            <div>
              <div className="label mb-1">{t("awsErrors.detail.history")}</div>
              {history.isLoading ? <LoadingBlock rows={1} /> : others.length === 0 ? (
                <p className="text-2xs text-fg-3">{t("awsErrors.detail.noHistory")}</p>
              ) : (
                <ul className="space-y-1 text-2xs text-fg-2">
                  {others.map((h) => (
                    <li key={h.id} className="flex flex-wrap items-center gap-1.5">
                      <span className="whitespace-nowrap">{fmtDate(h.at, locale)}</span>
                      <Badge tone={causeTone(h.cause)}>{t(`awsErrors.cause.${h.cause}` as TKey)}</Badge>
                      <Badge tone={STATUS_TONE[h.status]}>{t(`awsErrors.rowStatus.${h.status}` as TKey)}</Badge>
                      {h.action && <span className="font-mono">{h.action}</span>}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      )}
    </li>
  );
}

function FixPanel({ filter }: { filter: ErrorFilter }) {
  const { t, locale } = useI18n();
  const q = useQuery({ queryKey: ["aws-errors", "fix", filter], queryFn: () => api.remediation.errorFix(filter) });
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (q.isPending) return <LoadingBlock rows={4} />;
  const f = q.data;
  const needsRole = !f.role_known && f.snippets.some((s) => s.code.includes("<TAGRAIL_ROLE_ARN>"));
  return (
    <div className="space-y-4 text-sm">
      <p>{t(`awsErrors.fix.kind.${f.kind}` as TKey, { n: fmtNumber(f.keys ?? f.count, locale) })}</p>
      {f.boundary && <p className="text-xs text-warn">{t("awsErrors.fix.boundaryNote")}</p>}
      {f.principals.length > 0 && (
        <div>
          <div className="label mb-1">{t("awsErrors.fix.principal")}</div>
          {f.principals.map((p) => <div key={p} className="break-all font-mono text-xs">{p}</div>)}
        </div>
      )}
      {needsRole && <p className="text-xs text-warn">{t("awsErrors.fix.roleUnknown")}</p>}
      {f.accounts.length > 0 && (
        <p className="text-xs text-fg-3">{t("awsErrors.fix.where", { accounts: f.accounts.join(", "), regions: (f.regions ?? []).join(", ") || "—" })}</p>
      )}
      {(f.policy_arns ?? []).length > 0 && (
        <div>
          <div className="label mb-1">{t("awsErrors.fix.policyArns")}</div>
          {f.policy_arns!.map((a) => <div key={a} className="break-all font-mono text-xs">{a}</div>)}
        </div>
      )}
      {f.snippets.map((s) => (
        <div key={s.id} className="space-y-1">
          <CopyBlock code={s.code} label={t("awsErrors.fix.copy")} />
          {s.lang === "shell" && <p className="text-2xs text-fg-3">{t("awsErrors.fix.cliNote")}</p>}
        </div>
      ))}
      {f.kind === "ReadOnly" && <Link to="/app/accounts"><Button size="sm">{t("awsErrors.fix.accountsLink")}</Button></Link>}
    </div>
  );
}

/** One group: its resources (AWS message, planned tags, history) and the fix to apply on AWS before retrying. */
export function ErrorGroupDrawer({ group, by, filter, onClose, onRetry }: {
  group: ErrorGroup; by: ErrorGroupBy; filter: ErrorFilter; onClose: () => void; onRetry: (f: ErrorFilter) => void;
}) {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const [tab, setTab] = useState<"resources" | "fix">(by === "cause" ? "fix" : "resources");
  const [offset, setOffset] = useState(0);
  const rows = useQuery({
    queryKey: ["aws-errors", "rows", filter, offset], queryFn: () => api.remediation.errors(filter, offset, PAGE), enabled: tab === "resources",
  });
  const retryable = group.retryable > 0 && !(by === "cause" && NOT_RETRYABLE.has(group.cause ?? ""));
  return (
    <Drawer open onClose={onClose} width="max-w-2xl" title={<GroupTitle g={group} by={by} />}
      subtitle={`${fmtNumber(group.open, locale)} ${t("awsErrors.col.open").toLowerCase()} · ${fmtNumber(group.resolved, locale)} ${t("awsErrors.col.resolved").toLowerCase()} · ${fmtDate(group.last_at, locale)}`}>
      <div className="space-y-4">
        {by !== "cause" ? null : (
          <Tabs value={tab} onChange={(v) => setTab(v)} tabs={[
            { value: "fix", label: t("awsErrors.tabs.fix") }, { value: "resources", label: t("awsErrors.tabs.resources"), count: group.open + group.resolved },
          ]} />
        )}
        {tab === "fix" ? <FixPanel filter={filter} /> : rows.isError ? <ErrorState error={rows.error} onRetry={() => rows.refetch()} /> : rows.isPending ? <LoadingBlock rows={5} /> : (
          <>
            <ul className="divide-y divide-line text-sm">
              {rows.data.items.map((e) => <ErrorRow key={e.id} e={e} />)}
            </ul>
            <Pagination offset={offset} limit={PAGE} total={rows.data.total} onChange={setOffset} />
          </>
        )}
        <div className="border-t border-line pt-4">
          {retryable ? (
            <Button variant="primary" icon={<RotateCcw className="h-4 w-4" />} disabled={!can("remediation:apply")}
              title={can("remediation:apply") ? undefined : t("awsErrors.retry.noPermission")} onClick={() => onRetry(filter)}>
              {t("awsErrors.retry.buttonN", { n: fmtNumber(group.retryable, locale) })}
            </Button>
          ) : group.open > 0 && <p className="text-xs text-fg-3">{t("awsErrors.retry.notRetryable")}</p>}
        </div>
      </div>
    </Drawer>
  );
}
