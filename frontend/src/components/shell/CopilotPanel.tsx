import { ArrowUp, Check, Loader2, MessageSquarePlus, Sparkles, Square, Wrench, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useI18n, type TKey } from "../../i18n";
import { useAi } from "../../lib/ai-context";
import { streamSSE, type TokenUsage } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { errMsg } from "../../lib/toast-context";
import { AiDisclaimer, StreamCursor, TokenChip } from "../ai/kit";
import { Markdown } from "../ai/Markdown";
import { Button } from "../ui/Button";
import { EmptyState } from "../ui/States";
import { PlanCard } from "./PlanCard";

interface ToolCall { id: string; name?: string; status: string }
interface Msg {
  role: "user" | "assistant";
  content: string;
  tools?: ToolCall[];
  plans?: string[];
  usage?: TokenUsage;
  truncated?: boolean;
  streaming?: boolean;
  error?: boolean;
  interrupted?: boolean;
}

const MAX_HISTORY = 20;
const PAGE_SUGGESTIONS: Record<string, TKey[]> = {
  home: ["copilot.sug.home1", "copilot.sug.home2", "copilot.sug.home3"],
  inventory: ["copilot.sug.inventory1", "copilot.sug.inventory2", "copilot.sug.inventory3"],
  taxonomy: ["copilot.sug.taxonomy1", "copilot.sug.taxonomy2", "copilot.sug.taxonomy3"],
  remediation: ["copilot.sug.remediation1", "copilot.sug.remediation2", "copilot.sug.remediation3"],
  insights: ["copilot.sug.insights1", "copilot.sug.insights2", "copilot.sug.insights3"],
  agents: ["copilot.sug.agents1", "copilot.sug.agents2", "copilot.sug.home1"],
};
const TOOL_NAMES = new Set(["compliance_overview", "search_resources", "get_resource", "suggest_tags", "list_dimensions",
  "get_dimension", "list_regressions", "attribution", "list_proposals", "agents_activity", "value_cooccurrence", "tag_values",
  "preview_tag_change", "preview_fix", "preview_apply_proposals", "preview_exemption", "preview_restore_regressions"]);
const ACTIONS: TKey[] = ["copilot.act.list", "copilot.act.tag", "copilot.act.fix", "copilot.act.apply"];

export function CopilotPanel() {
  const { t, locale } = useI18n();
  const { can } = useAuth();
  const { status, enabled, screen, pendingPrompt, takePrompt } = useAi();
  const [messages, setMessages] = useState<Msg[]>([]);
  const [draft, setDraft] = useState("");
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const ctrl = useRef<AbortController | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const chips = Object.entries(screen).filter(([k, v]) => !hidden.has(`${k}=${v}`));

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [messages]);
  useEffect(() => () => ctrl.current?.abort(), []);

  const patchLast = (fn: (m: Msg) => Msg) => setMessages((ms) => ms.map((m, i) => (i === ms.length - 1 ? fn(m) : m)));

  const send = useCallback(async (text: string) => {
    const content = text.trim();
    if (!content || busy) return;
    const history = [...messages.filter((m) => !m.error && m.content), { role: "user" as const, content }]
      .slice(-MAX_HISTORY).map(({ role, content: c, plans }) => ({
        role, content: (c + (plans?.length ? `\n[${plans.map((p) => `plan card ${p}`).join(", ")}]` : "")).slice(0, 7900),
      }));
    setMessages((ms) => [...ms, { role: "user", content }, { role: "assistant", content: "", tools: [], streaming: true }]);
    setDraft("");
    setBusy(true);
    const c = new AbortController();
    ctrl.current = c;
    try {
      await streamSSE("POST", "/api/ai/copilot", (event, data) => {
        const d = data as { text?: string; id?: string; name?: string; status?: string; usage?: TokenUsage; detail?: string; truncated?: boolean };
        if (event === "delta") patchLast((m) => ({ ...m, content: m.content + (d.text ?? "") }));
        else if (event === "tool" && d.id) {
          patchLast((m) => {
            const tools = [...(m.tools ?? [])];
            const i = tools.findIndex((x) => x.id === d.id);
            if (i >= 0) tools[i] = { ...tools[i], status: d.status ?? tools[i].status };
            else tools.push({ id: d.id as string, name: d.name, status: d.status ?? "running" });
            // Text streamed before and after a tool call belongs to two model turns: keep them as separate paragraphs.
            const content = i < 0 && m.content && !m.content.endsWith("\n") ? `${m.content}\n\n` : m.content;
            return { ...m, tools, content };
          });
        } else if (event === "plan" && d.id) patchLast((m) => ({ ...m, plans: [...(m.plans ?? []).filter((p) => p !== d.id), d.id as string] }));
        else if (event === "done") patchLast((m) => ({ ...m, usage: d.usage, truncated: d.truncated }));
        else if (event === "error") patchLast((m) => ({ ...m, error: true, content: d.detail ?? "Error" }));
      }, {
        body: { messages: history, context: Object.fromEntries(chips), lang: locale },
        signal: c.signal,
      });
    } catch (e) {
      if (c.signal.aborted) patchLast((m) => ({ ...m, interrupted: true }));
      else patchLast((m) => ({ ...m, error: true, content: errMsg(e) }));
    } finally {
      patchLast((m) => ({ ...m, streaming: false }));
      setBusy(false);
    }
  }, [busy, messages, chips, locale]);

  useEffect(() => {
    if (!pendingPrompt) return;
    const id = setTimeout(() => {
      const p = takePrompt();
      if (p) void send(p);
    }, 0);
    return () => clearTimeout(id);
  }, [pendingPrompt, takePrompt, send]);

  if (status && !enabled) {
    return (
      <EmptyState
        icon={<Sparkles />}
        title={t("copilot.disabledTitle")}
        description={t("copilot.disabledText")}
        action={can("settings:write") ? (
          <Link to="/app/settings?tab=ai"><Button size="sm" variant="ai">{t("ai.configure")}</Button></Link>
        ) : undefined}
      />
    );
  }

  const suggestions = PAGE_SUGGESTIONS[screen.page] ?? PAGE_SUGGESTIONS.home;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex-1 space-y-4 overflow-y-auto p-4">
        {messages.length === 0 && (
          <div className="pt-4 text-center">
            <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-2xl bg-accent-2 text-white shadow-[0_0_30px_-6px_rgb(var(--accent-2)/0.8)]">
              <Sparkles className="h-5 w-5" />
            </div>
            <p className="font-display text-base font-semibold">{t("copilot.hello")}</p>
            <p className="mt-1 text-xs text-fg-2">{t("copilot.intro")}</p>
            <div className="mt-6 grid gap-2">
              {suggestions.map((k) => (
                <button key={k} type="button" onClick={() => void send(t(k))}
                  className="rounded-xl border border-line-strong bg-panel-2/50 px-3 py-2.5 text-left text-xs text-fg-2 transition hover:border-accent-2/60 hover:text-fg">
                  {t(k)}
                </button>
              ))}
            </div>
            <p className="mt-5 text-left text-2xs font-medium uppercase tracking-wide text-fg-3">{t("copilot.act.title")}</p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {ACTIONS.map((k) => (
                <button key={k} type="button" onClick={() => setDraft(t(k))}
                  className="rounded-full border border-accent-2/30 bg-accent-2/5 px-2.5 py-1 text-left text-2xs text-fg-2 transition hover:border-accent-2/60 hover:text-fg">
                  {t(k)}
                </button>
              ))}
            </div>
          </div>
        )}
        {messages.map((m, i) => (
          <div key={i} className={cn("flex", m.role === "user" ? "justify-end" : "justify-start")}>
            <div className={cn(
              "max-w-[92%] rounded-2xl px-3.5 py-2.5 text-sm",
              m.role === "user" ? "bg-accent-2/15 text-fg" : "w-full border border-line bg-panel-2/60 text-fg-2",
              m.error && "border-bad/40 text-bad",
            )}>
              {m.tools && m.tools.length > 0 && (
                <ul className="mb-2 space-y-0.5">
                  {m.tools.map((tool) => (
                    <li key={tool.id} className="flex items-center gap-1.5 text-2xs text-fg-3">
                      {tool.status === "running" ? <Loader2 className="h-3 w-3 animate-spin" /> : tool.status === "error"
                        ? <X className="h-3 w-3 text-bad" /> : <Check className="h-3 w-3 text-ok" />}
                      <Wrench className="h-3 w-3" />
                      {tool.name && TOOL_NAMES.has(tool.name) ? t(`ai.tool.${tool.name}` as TKey) : tool.name}
                    </li>
                  ))}
                </ul>
              )}
              {m.role === "assistant" ? (
                <Markdown text={m.content} cursor={<StreamCursor active={!!m.streaming} />} />
              ) : (
                <p className="whitespace-pre-wrap">{m.content}</p>
              )}
              {m.interrupted && <p className="mt-1 text-2xs text-fg-3">{t("copilot.interrupted")}</p>}
              {m.plans?.map((p) => <PlanCard key={p} id={p} onRegenerate={(title) => setDraft(t("plan.regeneratePrompt", { title }))} />)}
              {m.usage && <TokenChip usage={m.usage} truncated={m.truncated} className="mt-2" />}
            </div>
          </div>
        ))}
        <div ref={endRef} />
      </div>
      <form
        className="border-t border-line p-3"
        onSubmit={(e) => {
          e.preventDefault();
          void send(draft);
        }}
      >
        <div className="mb-2 flex flex-wrap items-center gap-1">
          {chips.map(([k, v]) => (
            <span key={k} className="inline-flex max-w-full items-center gap-1 rounded-full border border-line-strong bg-panel-2 px-2 py-0.5 text-2xs text-fg-2">
              <span className="text-fg-3">{t(`copilot.ctx.${k}` as TKey) || k}:</span>
              <span className="truncate font-mono">{v}</span>
              <button type="button" aria-label={t("copilot.removeCtx")} onClick={() => setHidden((h) => new Set(h).add(`${k}=${v}`))} className="text-fg-3 hover:text-fg">
                <X className="h-3 w-3" />
              </button>
            </span>
          ))}
          {messages.length > 0 && (
            <button type="button" className="ml-auto inline-flex items-center gap-1 text-2xs text-fg-3 hover:text-fg" disabled={busy}
              onClick={() => setMessages([])}>
              <MessageSquarePlus className="h-3 w-3" /> {t("copilot.newChat")}
            </button>
          )}
        </div>
        <div className="flex items-end gap-2 rounded-xl border border-line-strong bg-panel-2/60 p-2 focus-within:border-accent-2/60">
          <textarea
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void send(draft);
              }
            }}
            rows={2}
            maxLength={4000}
            placeholder={t("copilot.placeholder")}
            aria-label={t("copilot.placeholder")}
            className="max-h-40 flex-1 resize-none bg-transparent px-1 text-sm outline-none placeholder:text-fg-3"
          />
          {busy ? (
            <Button type="button" size="sm" variant="secondary" icon={<Square className="h-3.5 w-3.5" />} onClick={() => ctrl.current?.abort()} aria-label={t("copilot.stop")}>
              {t("copilot.stop")}
            </Button>
          ) : (
            <Button type="submit" size="sm" variant="ai" disabled={!draft.trim()} icon={<ArrowUp className="h-4 w-4" />} aria-label={t("copilot.send")} />
          )}
        </div>
        <AiDisclaimer className="mt-2 justify-center" />
      </form>
    </div>
  );
}
