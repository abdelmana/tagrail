import { ChevronDown, ChevronRight } from "lucide-react";
import { useState, type ReactNode } from "react";
import { ConfidenceBar, EvidenceList, SourceBadge } from "../../../../components/ai/kit";
import { Badge } from "../../../../components/ui/Badge";
import { useI18n } from "../../../../i18n";
import type { Evidence, SuggestionSource, TraceSpan } from "../../../../lib/api";
import { cn } from "../../../../lib/cn";
import { fmtNumber } from "../../../../lib/format";

type Data = Record<string, unknown>;
interface Change { op?: string; key: string; from?: string | null; to?: string | null; kind?: string; source?: string; confidence?: number; reason?: string; evidence?: Evidence[] }

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[110px_1fr] gap-2 text-xs">
      <dt className="text-fg-3">{label}</dt>
      <dd className="min-w-0 break-words text-fg-2">{children}</dd>
    </div>
  );
}

function Tags({ tags }: { tags: Record<string, string> }) {
  const entries = Object.entries(tags ?? {});
  if (!entries.length) return <span className="text-fg-3">∅</span>;
  return (
    <span className="flex flex-wrap gap-1">
      {entries.map(([k, v]) => (
        <span key={k} className="max-w-full break-all rounded border border-line bg-panel-2 px-1.5 py-0.5 font-mono text-2xs"><span className="text-fg-3">{k}=</span>{v}</span>
      ))}
    </span>
  );
}

function Changes({ changes }: { changes: Change[] }) {
  return (
    <ul className="space-y-1.5">
      {changes.map((c, i) => (
        <li key={i} className="rounded-lg border border-line bg-panel-2/40 p-2 text-xs">
          <div className="flex flex-wrap items-center gap-1.5 font-mono">
            <span className="font-semibold text-fg">{c.key}</span>
            {c.op === "remove" ? <span className="text-bad">− {c.from ?? "∅"}</span>
              : <><span className="text-fg-3 line-through">{c.from ?? "∅"}</span><span className="text-fg-3">→</span><span className="text-ok">{c.to ?? "∅"}</span></>}
            {c.source && <SourceBadge source={c.source as SuggestionSource} />}
          </div>
          {typeof c.confidence === "number" && <ConfidenceBar value={c.confidence} className="mt-1 max-w-[220px]" />}
          {c.reason && <p className="mt-1 text-2xs text-fg-3">{c.reason}</p>}
          {Array.isArray(c.evidence) && <EvidenceList evidence={c.evidence} />}
        </li>
      ))}
    </ul>
  );
}

function Prompt({ text }: { text: string }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  return (
    <div>
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open}
        className="inline-flex items-center gap-1 text-2xs font-medium text-accent hover:underline">
        {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}{t("trace.detail.prompt")}
      </button>
      {open && <pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap rounded-lg border border-line bg-bg/60 p-2 font-mono text-2xs text-fg-2">{text}</pre>}
    </div>
  );
}

/** Clues the LLM received for one resource: its tags, its linked resources' tags and the neighbour hints. */
export function Clues({ d, className }: { d: Data; className?: string }) {
  const { t } = useI18n();
  const linked = (d.linked as { rel?: string; type?: string; name?: string; tags?: Record<string, string> }[]) ?? [];
  const hints = Object.entries((d.hints as Record<string, [string, number][]>) ?? {});
  return (
    <div className={cn("space-y-2", className)}>
      <div>
        <div className="mb-1 text-2xs font-medium uppercase tracking-wide text-fg-3">{t("trace.clue.tags")}</div>
        <Tags tags={(d.tags as Record<string, string>) ?? {}} />
      </div>
      {linked.length > 0 && (
        <div>
          <div className="mb-1 text-2xs font-medium uppercase tracking-wide text-fg-3">{t("trace.clue.linked")}</div>
          <ul className="space-y-1">
            {linked.map((l, i) => (
              <li key={i} className="text-2xs">
                <span className="text-fg-3">{l.rel} · {l.type}</span> <span className="font-medium text-fg">{l.name}</span>
                <div className="mt-0.5"><Tags tags={l.tags ?? {}} /></div>
              </li>
            ))}
          </ul>
        </div>
      )}
      {hints.length > 0 && (
        <div>
          <div className="mb-1 text-2xs font-medium uppercase tracking-wide text-fg-3">{t("trace.clue.hints")}</div>
          <ul className="space-y-1">
            {hints.map(([k, hs]) => (
              <li key={k} className="text-2xs">
                <span className="font-mono text-fg">{k}</span>
                <span className="ml-1 inline-flex flex-wrap gap-1 align-middle">
                  {hs.map(([v, s]) => (
                    <span key={v} className="inline-flex max-w-full items-center gap-1 break-all rounded border border-line px-1 font-mono">
                      {v}<span className="inline-block h-1 rounded-full bg-ok" style={{ width: `${Math.max(4, s * 36)}px` }} aria-hidden /><span className="text-fg-3">{Math.round(s * 100)}%</span>
                    </span>
                  ))}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {((d.rules as string[]) ?? []).length > 0 && (
        <div className="text-2xs"><span className="text-fg-3">{t("trace.clue.rules")} :</span> {(d.rules as string[]).join(", ")}</div>
      )}
    </div>
  );
}

/** Real inputs / outputs of one span, rendered by kind of tool. */
export function SpanDetail({ span }: { span: TraceSpan }) {
  const { t, locale } = useI18n();
  const d = span.data as Data;
  const n = span.name;
  let body: ReactNode;
  if (n === "rules.evaluate") {
    const vs = (d.violations as { key: string; code: string; current?: string | null }[]) ?? [];
    body = vs.length ? (
      <ul className="space-y-0.5 text-xs">
        {vs.map((v, i) => <li key={i} className="font-mono"><span className="text-fg">{v.key}</span> <Badge tone="warn">{v.code}</Badge> <span className="text-fg-3">{v.current ?? "∅"}</span></li>)}
      </ul>
    ) : <p className="text-xs text-ok">{t("trace.detail.compliant")}</p>;
  } else if (n === "rules.deterministic" || n.startsWith("skill:") || n === "proposal.save") {
    body = (
      <div className="space-y-2">
        {typeof d.message === "string" && <p className="text-xs text-fg-2">{d.message}</p>}
        <Changes changes={(d.changes as Change[]) ?? []} />
        {((d.unresolved as string[]) ?? []).length > 0 && <Row label={t("trace.detail.unresolved")}>{(d.unresolved as string[]).join(", ")}</Row>}
        {typeof d.reason === "string" && d.reason && <Row label={t("trace.detail.reason")}>{d.reason}</Row>}
      </div>
    );
  } else if (n === "llm.question") {
    body = (
      <div className="space-y-2">
        <Row label={t("trace.detail.asked")}><span className="font-mono">{((d.keys as string[]) ?? []).join(", ")}</span></Row>
        <Clues d={d} />
        {typeof d.prompt === "string" && <Prompt text={d.prompt} />}
      </div>
    );
  } else if (n.startsWith("bedrock.converse")) {
    const answer = (d.answer as { ref: string; key: string; value: string; confidence: number; evidence?: string }[]) ?? [];
    const names = (d.resources as Record<string, string>) ?? {};
    body = (
      <div className="space-y-2">
        <Row label={t("trace.detail.model")}><span className="font-mono">{String(d.model ?? "—")}</span></Row>
        <Row label={t("trace.detail.tokens")}>
          {fmtNumber(span.tokens_in, locale)} → {fmtNumber(span.tokens_out, locale)}{d.cache_read ? ` · ${t("ai.cached", { n: fmtNumber(Number(d.cache_read), locale) })}` : ""}
        </Row>
        {Array.isArray(d.rejected) && <Row label={t("trace.detail.repairOf")}><ul>{(d.rejected as string[]).map((l, i) => <li key={i} className="font-mono text-2xs">{l}</li>)}</ul></Row>}
        <div className="overflow-x-auto">
          <table className="w-full text-2xs">
            <thead className="text-left text-fg-3"><tr><th className="py-1">{t("trace.detail.resource")}</th><th>{t("trace.detail.key")}</th><th>{t("trace.detail.value")}</th><th className="text-right">%</th></tr></thead>
            <tbody className="divide-y divide-line">
              {answer.map((a, i) => (
                <tr key={i} title={a.evidence}>
                  <td className="max-w-[160px] truncate py-1">{names[a.ref] ?? a.ref}</td><td className="font-mono">{a.key}</td>
                  <td className="font-mono text-fg">{a.value}</td><td className="text-right font-mono">{Math.round(a.confidence * 100)}</td>
                </tr>
              ))}
              {!answer.length && <tr><td colSpan={4} className="py-2 text-fg-3">{t("trace.detail.noAnswer")}</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    );
  } else if (n === "referential.validate") {
    body = (
      <div className="space-y-1">
        <Row label={t("trace.detail.verdict")}>
          <Badge tone={span.status === "ok" ? "ok" : span.status === "rejected" ? "warn" : "neutral"}>{t(`trace.status.${span.status}`)}</Badge>
          {d.round === "repair" && <Badge tone="violet" className="ml-1">{t("trace.detail.repair")}</Badge>}
        </Row>
        <Row label={t("trace.detail.proposed")}><span className="font-mono">{String(d.key)} = {String(d.value)}</span></Row>
        {typeof d.confidence === "number" && <Row label={t("ai.confidence")}><ConfidenceBar value={d.confidence} className="max-w-[220px]" /></Row>}
        {typeof d.evidence === "string" && d.evidence && <Row label={t("trace.detail.evidence")}>{d.evidence}</Row>}
        {typeof d.reason === "string" && d.reason && <Row label={t("trace.detail.reason")}>{d.reason}</Row>}
      </div>
    );
  } else if (n.startsWith("neighbours.")) {
    body = (
      <div className="space-y-1">
        <Row label={t("trace.detail.key")}><span className="font-mono">{String(d.key)}</span></Row>
        {d.value != null && <Row label={t("trace.detail.value")}><span className="font-mono">{String(d.value)}</span></Row>}
        {d.candidates != null && <Row label={t("trace.detail.candidates")}><Tags tags={d.candidates as Record<string, string>} /></Row>}
        {typeof d.confidence === "number" && <Row label={t("ai.confidence")}><ConfidenceBar value={d.confidence} className="max-w-[220px]" /></Row>}
        {typeof d.reason === "string" && <Row label={t("trace.detail.reason")}>{d.reason}</Row>}
        {Array.isArray(d.evidence) && <EvidenceList evidence={d.evidence as Evidence[]} max={4} />}
        {Array.isArray(d.hints) && <Row label={t("trace.clue.hints")}>{(d.hints as [string, number][]).map(([v, s]) => `${v} ${Math.round(s * 100)}%`).join(" · ")}</Row>}
      </div>
    );
  } else {
    const entries = Object.entries(d).filter(([, v]) => v !== null && v !== "" && !(Array.isArray(v) && !v.length));
    body = entries.length ? (
      <dl className="space-y-1">
        {entries.map(([k, v]) => (
          <Row key={k} label={k}>
            {typeof v === "object" ? <pre className="whitespace-pre-wrap font-mono text-2xs">{JSON.stringify(v, null, 1)}</pre> : <span className="font-mono">{String(v)}</span>}
          </Row>
        ))}
      </dl>
    ) : <p className="text-xs text-fg-3">—</p>;
  }
  return <div className="rounded-lg border border-line bg-panel/60 p-3">{body}</div>;
}
