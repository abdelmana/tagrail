import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, BookOpenCheck, Bot, CornerDownLeft, HelpCircle, Plus, Sparkles, Trash2, TriangleAlert, User } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Input, Textarea, Toggle } from "../../components/ui/Field";
import { ConfirmButton } from "../../components/ui/Layout";
import { EmptyState, LoadingBlock } from "../../components/ui/States";
import { useI18n, type TFn, type TKey } from "../../i18n";
import {
  api, type Agent, type AgentSkill, type ChatMsg, type SkillCondition, type SkillFix, type SkillInput, type SkillOrigin, type SkillSpec,
  type SkillStats,
} from "../../lib/api";
import { useAi } from "../../lib/ai-context";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { fmtNumber } from "../../lib/format";
import { errMsg, useToast } from "../../lib/toast-context";

// ── Human-readable rendering of a spec ─────────────────────────────────────

function condText(c: SkillCondition, t: TFn): string {
  const field = t(`agents.skills.field.${c.field}` as TKey) + (c.field === "tag" && c.key ? ` ${c.key}` : "");
  const op = t(`agents.skills.op.${c.op}` as TKey);
  const val = c.values?.length ? c.values.join(", ") : c.value ?? "";
  return `${field} ${op}${val ? ` ${val}` : ""}`;
}

function fixText(f: SkillFix, t: TFn): string {
  if (f.op === "remove") return `${f.key} : ${t("agents.skills.remove")}`;
  const src = f.source ?? "const";
  let rhs = src === "const" ? `« ${f.value ?? ""} »`
    : src === "tag" ? t("agents.skills.fromTag", { key: f.source_key ?? "?" })
      : src === "name" ? t("agents.skills.fromName", { pattern: f.pattern ?? "" })
        : src === "name_token" ? t(f.mapping?.length ? "agents.skills.fromNameToken" : "agents.skills.fromNameTokenRef")
          : src === "account_token" ? t(f.mapping?.length ? "agents.skills.fromAccountToken" : "agents.skills.fromAccountTokenRef")
            : t("agents.skills.fromTemplate", { template: f.template ?? "" });
  const extra = [
    f.mapping?.length ? (f.mapping.length <= 4 ? f.mapping.map((m) => `${m.from}→${m.to}`).join(", ") : t("agents.skills.mapping", { n: f.mapping.length })) : "",
    f.default ? t("agents.skills.fallback", { v: f.default }) : "",
    f.transform && f.transform !== "none" ? f.transform : "",
    f.last_resort ? t("agents.skills.lastResort") : "",
  ].filter(Boolean);
  if (extra.length) rhs += ` (${extra.join(", ")})`;
  return `${f.key} ← ${rhs}`;
}

export function SkillSpecView({ spec, compact = false }: { spec: SkillSpec; compact?: boolean }) {
  const { t } = useI18n();
  const rows: { label: string; items: string[]; empty?: string; tone: string }[] = [
    { label: t("agents.skills.scope"), items: spec.scope.map((c) => condText(c, t)), empty: t("agents.skills.everywhere"), tone: "text-fg-2" },
    { label: t("agents.skills.checks"), items: spec.checks.map((c) => condText(c, t)), empty: t("agents.skills.impliedChecks"), tone: "text-warn" },
    { label: t("agents.skills.fixes"), items: spec.fixes.map((f, i) => `${spec.fixes.length > 1 ? `${i + 1}. ` : ""}${fixText(f, t)}`), tone: "text-ok" },
  ];
  return (
    <dl className={cn("space-y-2 text-xs", compact && "space-y-1")}>
      {rows.filter((r) => r.items.length || r.empty).map((r) => (
        <div key={r.label} className="grid grid-cols-[6.5rem_1fr] gap-2">
          <dt className="pt-0.5 text-2xs font-medium uppercase tracking-wide text-fg-3">{r.label}</dt>
          <dd className="flex flex-wrap gap-1">
            {r.items.length ? r.items.map((x, i) => (
              <span key={i} className={cn("rounded-md border border-line bg-panel-2/50 px-1.5 py-0.5 font-mono text-2xs", r.tone)}>{x}</span>
            )) : <span className="text-2xs italic text-fg-3">{r.empty}</span>}
          </dd>
        </div>
      ))}
      {spec.fixes.some((f) => (f.mapping?.length ?? 0) > 4) && (
        <div className="grid grid-cols-[6.5rem_1fr] gap-2">
          <dt className="pt-0.5 text-2xs font-medium uppercase tracking-wide text-fg-3">{t("agents.skills.mappings")}</dt>
          <dd className="space-y-1">
            {spec.fixes.map((f, i) => (f.mapping?.length ?? 0) > 4 && (
              <div key={i} className="flex flex-wrap gap-1 font-mono text-2xs">
                <span className="text-fg-3">{spec.fixes.length > 1 ? `${i + 1}.` : ""}</span>
                {f.mapping!.map((m) => <span key={m.from} className="rounded bg-panel-2 px-1 text-fg-2">{m.from}→{m.to}</span>)}
              </div>
            ))}
          </dd>
        </div>
      )}
      {spec.ai_guidance && (
        <div className="grid grid-cols-[6.5rem_1fr] gap-2">
          <dt className="pt-0.5 text-2xs font-medium uppercase tracking-wide text-fg-3">{t("agents.skills.guidance")}</dt>
          <dd className="flex items-start gap-1 text-2xs text-accent-2"><Sparkles className="mt-0.5 h-3 w-3 shrink-0" />{spec.ai_guidance}</dd>
        </div>
      )}
    </dl>
  );
}

const ORIGINS: { k: SkillOrigin; bar: string; text: string }[] = [
  { k: "skill", bar: "bg-ok", text: "text-ok" },
  { k: "neighbour", bar: "bg-accent", text: "text-accent" },
  { k: "ai", bar: "bg-accent-2", text: "text-accent-2" },
  { k: "none", bar: "bg-line-strong", text: "text-fg-3" },
];

function PreviewBlock({ preview, spec }: { preview: Partial<SkillStats>; spec?: SkillSpec }) {
  const { t, locale } = useI18n();
  const origin = preview.by_origin;
  const total = origin ? Object.values(origin).reduce((a, b) => a + b, 0) : 0;
  const defaultValue = spec?.fixes.find((f) => f.last_resort)?.value;
  return (
    <div>
      <div className="mb-2 text-2xs font-medium uppercase tracking-wide text-fg-3">{t("agents.skills.preview")}</div>
      <div className="grid grid-cols-2 gap-2">
        {([["matched", preview.matched, ""], ["violated", preview.violated, preview.violated ? "text-warn" : ""]] as const).map(([k, v, tone]) => (
          <div key={k} className="rounded-lg border border-line bg-panel-2/30 p-2 text-center">
            <div className={cn("font-display text-lg font-semibold tabular-nums", tone)}>{fmtNumber(v ?? 0, locale)}</div>
            <div className="text-2xs text-fg-3">{t(`agents.skills.${k}` as TKey)}</div>
          </div>
        ))}
      </div>
      {origin && total > 0 && (
        <div className="mt-3">
          <div className="mb-1.5 flex items-baseline justify-between gap-2 text-2xs text-fg-2">
            <span>{t("agents.skills.howFixed", { n: fmtNumber(preview.violated ?? total, locale) })}</span>
            {preview.pipeline_sampled && <span className="text-fg-3">{t("agents.skills.sampled")}</span>}
          </div>
          <div className="flex h-2 overflow-hidden rounded-full bg-panel-2">
            {ORIGINS.map((o) => origin[o.k] ? <div key={o.k} className={o.bar} style={{ width: `${(100 * origin[o.k]) / total}%` }} /> : null)}
          </div>
          <ul className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-2xs">
            {ORIGINS.map((o) => (
              <li key={o.k} className="flex items-center gap-1.5">
                <span className={cn("h-2 w-2 rounded-full", o.bar)} />
                <span className="flex-1 text-fg-2">{t(`agents.skills.origin.${o.k}` as TKey)}</span>
                <span className={cn("font-mono font-semibold", o.text)}>{fmtNumber(origin[o.k], locale)}</span>
              </li>
            ))}
          </ul>
          {!!preview.ai_default && defaultValue && (
            <p className="mt-2 text-2xs text-fg-3">{t("agents.skills.aiDefault", { n: fmtNumber(preview.ai_default, locale), v: defaultValue })}</p>
          )}
        </div>
      )}
      {!!preview.examples?.length && (
        <>
          <div className="mb-1 mt-3 text-2xs font-medium uppercase tracking-wide text-fg-3">{t("agents.skills.examples")}</div>
          <ul className="max-h-56 space-y-1.5 overflow-y-auto">
            {preview.examples.map((e) => {
              const o = ORIGINS.find((x) => x.k === e.origin);
              return (
                <li key={e.resource_id} className="rounded-lg border border-line px-2.5 py-1.5 text-2xs">
                  <div className="flex flex-wrap items-center gap-x-1.5">
                    {o && <span className={cn("h-1.5 w-1.5 rounded-full", o.bar)} title={t(`agents.skills.origin.${o.k}` as TKey)} />}
                    <Link to={`/app/inventory?resource=${e.resource_id}`} className="font-medium text-fg hover:text-accent">{e.name}</Link>
                    <span className="text-fg-3">{e.resource_type} · {e.account}</span>
                  </div>
                  {e.changes.map((c) => (
                    <div key={c.key} className="mt-0.5 font-mono">
                      {c.key}: <span className="text-fg-3 line-through">{c.from ?? "∅"}</span> → <span className={o?.text ?? "text-ok"}>{c.to ?? "∅"}</span>
                    </div>
                  ))}
                  {e.open_keys?.map((k) => {
                    const fb = e.fallback?.find((f) => f.key === k);
                    return (
                      <div key={k} className="mt-0.5 font-mono text-accent-2">
                        {k}: {fb ? <>{t("agents.skills.aiThen")} <span className="text-fg-2">{fb.to}</span></> : t("agents.skills.toAi")}
                      </div>
                    );
                  })}
                  {!e.changes.length && !e.open_keys?.length && e.failed?.map((f) => <div key={f} className="mt-0.5 font-mono text-warn">{f}</div>)}
                </li>
              );
            })}
          </ul>
        </>
      )}
    </div>
  );
}

// ── List ───────────────────────────────────────────────────────────────────

function toInput(s: AgentSkill, patch: Partial<SkillInput> = {}): SkillInput {
  return { name: s.name, description: s.description, spec: s.spec, enabled: s.enabled, auto_apply: s.auto_apply, chat: s.chat, ...patch };
}

export function SkillsPanel({ agent }: { agent: Agent }) {
  const { t } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [editing, setEditing] = useState<AgentSkill | "new" | null>(null);
  const skills = useQuery({ queryKey: ["agent-skills", agent.id], queryFn: () => api.agents.skills(agent.id) });
  const update = useMutation({
    mutationFn: ({ s, patch }: { s: AgentSkill; patch: Partial<SkillInput> }) => api.agents.updateSkill(agent.id, s.id, toInput(s, patch)),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["agent-skills", agent.id] }); qc.invalidateQueries({ queryKey: ["agents"] }); },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });
  const write = can("agents:write");

  if (editing) {
    return <SkillDesigner agent={agent} skill={editing === "new" ? undefined : editing} onDone={() => setEditing(null)} />;
  }
  return (
    <div className="space-y-4">
      <div className="flex items-start gap-3 rounded-xl border border-accent-2/25 bg-accent-2/5 p-3 text-xs text-fg-2">
        <BookOpenCheck className="mt-0.5 h-4 w-4 shrink-0 text-accent-2" />
        <p className="flex-1">{t("agents.skills.intro")}</p>
        {write && <Button size="sm" variant="ai" icon={<Plus className="h-4 w-4" />} onClick={() => setEditing("new")}>{t("agents.skills.add")}</Button>}
      </div>
      {skills.isPending ? <LoadingBlock rows={2} /> : !skills.data?.length ? (
        <EmptyState className="py-8" icon={<BookOpenCheck />} title={t("agents.skills.empty")} />
      ) : (
        <ul className="space-y-3">
          {skills.data.map((s) => (
            <li key={s.id} className={cn("rounded-xl border border-line p-4", !s.enabled && "opacity-60")}>
              <div className="flex flex-wrap items-start gap-3">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">{s.name}</span>
                    <Badge tone={s.spec.severity === "critical" || s.spec.severity === "high" ? "bad" : s.spec.severity === "medium" ? "warn" : "neutral"}>
                      {t(`severity.${s.spec.severity}` as TKey)}
                    </Badge>
                    <Badge>{t("agents.skills.confidence", { n: Math.round(s.spec.confidence * 100) })}</Badge>
                  </div>
                  {s.description && <p className="mt-1 line-clamp-2 text-xs italic text-fg-3">« {s.description} »</p>}
                </div>
                {write && (
                  <div className="flex items-center gap-1">
                    <Button size="xs" variant="aiSoft" icon={<Sparkles className="h-3.5 w-3.5" />} onClick={() => setEditing(s)}>{t("agents.skills.refine")}</Button>
                    <ConfirmButton size="xs" variant="ghost" icon={<Trash2 className="h-3.5 w-3.5" />} aria-label={t("common.delete")}
                      title={t("common.delete")} message={t("agents.skills.deleteText", { name: s.name })}
                      onConfirm={async () => {
                        await api.agents.deleteSkill(agent.id, s.id);
                        qc.invalidateQueries({ queryKey: ["agent-skills", agent.id] });
                        qc.invalidateQueries({ queryKey: ["agents"] });
                      }} />
                  </div>
                )}
              </div>
              <div className="mt-3"><SkillSpecView spec={s.spec} compact /></div>
              <div className="mt-3 flex flex-wrap items-center gap-x-6 gap-y-2 border-t border-line pt-3">
                {s.stats.matched !== undefined && (
                  <span className="text-2xs text-fg-3">{t("agents.skills.stats", { violated: s.stats.violated ?? 0, matched: s.stats.matched ?? 0, fixable: s.stats.fixable ?? 0 })}</span>
                )}
                {write && (
                  <div className="ml-auto flex items-center gap-5">
                    <Toggle checked={s.enabled} onChange={(v) => update.mutate({ s, patch: { enabled: v } })} label={<span className="text-xs">{t("agents.skills.enabled")}</span>} />
                  </div>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// ── Designer chat ──────────────────────────────────────────────────────────

function SkillDesigner({ agent, skill, onDone }: { agent: Agent; skill?: AgentSkill; onDone: () => void }) {
  const { t, locale } = useI18n();
  const { enabled: aiOn } = useAi();
  const toast = useToast();
  const qc = useQueryClient();
  const [messages, setMessages] = useState<ChatMsg[]>(skill?.chat ?? []);
  const [input, setInput] = useState("");
  const [draft, setDraft] = useState<{ name: string; spec: SkillSpec } | null>(skill ? { name: skill.name, spec: skill.spec } : null);
  const [name, setName] = useState(skill?.name ?? "");
  const [preview, setPreview] = useState<Partial<SkillStats> | null>(skill?.stats ?? null);
  const [errors, setErrors] = useState<string[]>([]);
  const [assumed, setAssumed] = useState<string[]>([]);
  const [question, setQuestion] = useState(false);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => { endRef.current?.scrollIntoView({ block: "nearest" }); }, [messages]);

  const send = useMutation({
    mutationFn: (history: ChatMsg[]) =>
      api.agents.assistSkill(agent.id, history, draft ? { name: name || draft.name, ...draft.spec } : null, locale),
    onSuccess: (r, history) => {
      setMessages([...history, { role: "assistant", content: r.reply || (r.errors.length ? r.errors.join(" · ") : "…") }]);
      setErrors(r.errors);
      setAssumed(r.assumptions ?? []);
      setQuestion(r.status === "question");
      if (r.draft) {
        setDraft(r.draft);
        if (!name || name === draft?.name) setName(r.draft.name);
        setPreview(r.preview);
      }
    },
    onError: (e, history) => {
      setMessages(history);
      toast.push(errMsg(e), "bad");
    },
  });
  const ask = (text: string) => {
    const content = text.trim();
    if (!content || send.isPending) return;
    const history: ChatMsg[] = [...messages, { role: "user", content }];
    setMessages(history);
    setInput("");
    send.mutate(history);
  };

  const save = useMutation({
    mutationFn: () => {
      const said = messages.filter((m) => m.role === "user").map((m) => m.content).join("\n");
      const body: SkillInput = {
        name: name.trim() || draft!.name, description: (skill?.description && !said ? skill.description : said).slice(0, 4000),
        spec: draft!.spec, enabled: skill?.enabled ?? true, auto_apply: skill?.auto_apply ?? false, chat: messages.slice(-40),
      };
      return skill ? api.agents.updateSkill(agent.id, skill.id, body) : api.agents.createSkill(agent.id, body);
    },
    onSuccess: () => {
      toast.push(t("agents.skills.saved"), "ok");
      qc.invalidateQueries({ queryKey: ["agent-skills", agent.id] });
      qc.invalidateQueries({ queryKey: ["agents"] });
      onDone();
    },
    onError: (e) => toast.push(errMsg(e), "bad"),
  });

  const examples = [t("agents.skills.ex1"), t("agents.skills.ex2"), t("agents.skills.ex3")];

  return (
    <div>
      <button type="button" onClick={onDone} className="mb-3 flex items-center gap-1.5 text-xs text-fg-3 hover:text-fg">
        <ArrowLeft className="h-3.5 w-3.5" /> {t("agents.skills.back")}
      </button>
      {!aiOn && <p className="mb-3 rounded-lg border border-warn/30 bg-warn/10 px-3 py-2 text-xs text-warn">{t("agents.skills.aiOff")}</p>}
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
        <section className="flex min-h-[26rem] flex-col rounded-xl border border-line">
          <h4 className="flex items-center gap-2 border-b border-line px-4 py-2.5 text-sm font-semibold">
            <Sparkles className="h-4 w-4 text-accent-2" /> {t("agents.skills.chatTitle")}
          </h4>
          <div className="max-h-[48vh] flex-1 space-y-3 overflow-y-auto p-4" aria-live="polite">
            <Bubble role="assistant">{t("agents.skills.welcome")}</Bubble>
            {messages.length === 0 && (
              <div className="flex flex-col gap-1.5 pl-8">
                {examples.map((e) => (
                  <button key={e} type="button" onClick={() => setInput(e)}
                    className="rounded-lg border border-accent-2/25 bg-accent-2/5 px-3 py-1.5 text-left text-2xs text-fg-2 hover:border-accent-2/50 hover:text-fg">
                    {e}
                  </button>
                ))}
              </div>
            )}
            {messages.map((m, i) => <Bubble key={i} role={m.role}>{m.content}</Bubble>)}
            {send.isPending && <Bubble role="assistant"><span className="text-fg-3 motion-safe:animate-pulse">{t("agents.skills.thinking")}</span></Bubble>}
            <div ref={endRef} />
          </div>
          <div className="border-t border-line p-3">
            <div className="flex items-end gap-2">
              <Textarea
                rows={2} value={input} maxLength={4000} placeholder={t("agents.skills.placeholder")} disabled={!aiOn}
                className="min-h-[3.25rem] flex-1 resize-none text-sm"
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(input); } }}
              />
              <Button variant="ai" icon={<CornerDownLeft className="h-4 w-4" />} loading={send.isPending} disabled={!aiOn || !input.trim()} onClick={() => ask(input)}>
                {t("agents.skills.send")}
              </Button>
            </div>
          </div>
        </section>

        <section className="rounded-xl border border-line p-4">
          <h4 className="mb-3 flex items-center gap-2 text-sm font-semibold"><BookOpenCheck className="h-4 w-4 text-accent" />{t("agents.skills.draft")}</h4>
          {!draft ? (
            <p className="py-10 text-center text-xs text-fg-3">{t("agents.skills.noDraft")}</p>
          ) : (
            <div className="space-y-4">
              {question && (
                <p className="flex items-center gap-1.5 text-2xs text-accent-2"><HelpCircle className="h-3.5 w-3.5" />{t("agents.skills.question")}</p>
              )}
              <label className="block">
                <span className="mb-1 block text-2xs font-medium text-fg-3">{t("agents.skills.name")}</span>
                <Input value={name} maxLength={120} onChange={(e) => setName(e.target.value)} />
              </label>
              <div className="flex flex-wrap gap-1.5">
                <Badge tone={draft.spec.severity === "critical" || draft.spec.severity === "high" ? "bad" : draft.spec.severity === "medium" ? "warn" : "neutral"}>
                  {t(`severity.${draft.spec.severity}` as TKey)}
                </Badge>
                <Badge>{t("agents.skills.confidence", { n: Math.round(draft.spec.confidence * 100) })}</Badge>
                {draft.spec.message && <span className="text-2xs text-fg-2">{draft.spec.message}</span>}
              </div>
              <SkillSpecView spec={draft.spec} />
              {errors.length > 0 && (
                <div className="rounded-lg border border-warn/30 bg-warn/10 p-3 text-2xs text-warn">
                  <div className="mb-1 flex items-center gap-1.5 font-medium"><TriangleAlert className="h-3.5 w-3.5" />{t("agents.skills.errors")}</div>
                  <ul className="list-inside list-disc space-y-0.5">{errors.map((e) => <li key={e}>{e}</li>)}</ul>
                </div>
              )}
              {assumed.length > 0 && errors.length === 0 && (
                <div className="rounded-lg border border-warn/30 bg-warn/5 p-3 text-2xs">
                  <div className="mb-1 flex items-center gap-1.5 font-medium text-warn"><TriangleAlert className="h-3.5 w-3.5" />{t("agents.skills.assumedTitle")}</div>
                  <p className="mb-2 text-fg-2">{t("agents.skills.assumedHint")}</p>
                  <div className="mb-2 flex flex-wrap gap-1 font-mono">{assumed.map((a) => <span key={a} className="rounded bg-warn/10 px-1.5 py-0.5 text-warn">{a}</span>)}</div>
                  <div className="flex flex-wrap gap-2">
                    <Button size="xs" variant="secondary" disabled={send.isPending} onClick={() => ask(t("agents.skills.assumedConfirmMsg", { list: assumed.join(", ") }))}>{t("agents.skills.assumedConfirm")}</Button>
                    <Button size="xs" variant="ghost" disabled={send.isPending} onClick={() => ask(t("agents.skills.assumedRemoveMsg", { list: assumed.join(", ") }))}>{t("agents.skills.assumedRemove")}</Button>
                  </div>
                </div>
              )}
              {preview && errors.length === 0 && <PreviewBlock preview={preview} spec={draft.spec} />}
              <div className="flex justify-end">
                <Button variant="primary" icon={<BookOpenCheck className="h-4 w-4" />} loading={save.isPending}
                  disabled={errors.length > 0 || send.isPending} onClick={() => save.mutate()}>
                  {skill ? t("agents.skills.update") : t("agents.skills.save")}
                </Button>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

function Bubble({ role, children }: { role: ChatMsg["role"]; children: ReactNode }) {
  const mine = role === "user";
  return (
    <div className={cn("flex items-start gap-2", mine && "flex-row-reverse")}>
      <span className={cn("mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full",
        mine ? "bg-accent/15 text-accent" : "bg-accent-2/15 text-accent-2")}>
        {mine ? <User className="h-3.5 w-3.5" /> : <Bot className="h-3.5 w-3.5" />}
      </span>
      <div className={cn("max-w-[85%] whitespace-pre-wrap rounded-2xl px-3 py-2 text-xs leading-relaxed",
        mine ? "rounded-tr-sm bg-accent/10 text-fg" : "rounded-tl-sm bg-panel-2/70 text-fg-2")}>
        {children}
      </div>
    </div>
  );
}
