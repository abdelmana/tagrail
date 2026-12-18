import { ChevronDown, ChevronUp, MessageSquare, RotateCcw, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";
import { useI18n } from "../../i18n";
import { useAi } from "../../lib/ai-context";
import { useAiStream } from "../../lib/useAiStream";
import { Button } from "../ui/Button";
import { Card, CardHeader } from "../ui/Card";
import { Skeleton } from "../ui/States";
import { AiButton, AiDisclaimer, StreamCursor, TokenChip } from "./kit";
import { Markdown } from "./Markdown";

const COLLAPSE_KEY = "tw.briefing.collapsed";

/** Command center: streamed daily AI briefing (cached server-side for 1 h). */
export function BriefingCard() {
  const { t, locale } = useI18n();
  const { enabled, status, ask } = useAi();
  const s = useAiStream();
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem(COLLAPSE_KEY) === "1");
  const { start } = s;

  useEffect(() => {
    if (!enabled || collapsed) return;
    const id = setTimeout(() => void start("/api/ai/briefing", { lang: locale }), 0);
    return () => clearTimeout(id);
  }, [enabled, collapsed, locale, start]);

  const toggle = () => {
    localStorage.setItem(COLLAPSE_KEY, collapsed ? "0" : "1");
    setCollapsed(!collapsed);
  };
  const streaming = s.status === "streaming";

  return (
    <Card className="mb-4 border-accent-2/30">
      <CardHeader
        icon={<Sparkles className="h-4 w-4 text-accent-2" />}
        title={t("ai.briefing.title")}
        subtitle={s.cached ? t("ai.briefing.cached") : t("ai.briefing.subtitle")}
        actions={
          <div className="flex items-center gap-1">
            {enabled && !collapsed && (
              <>
                <Button size="xs" variant="ghost" icon={<RotateCcw className="h-3.5 w-3.5" />} disabled={streaming}
                  onClick={() => void s.start("/api/ai/briefing", { lang: locale, refresh: true })}>{t("ai.briefing.regenerate")}</Button>
                <Button size="xs" variant="aiSoft" icon={<MessageSquare className="h-3.5 w-3.5" />} disabled={!s.text}
                  onClick={() => ask(t("ai.briefing.deepen"))}>{t("ai.briefing.copilot")}</Button>
              </>
            )}
            <button type="button" onClick={toggle} className="rounded p-1 text-fg-3 hover:text-fg" aria-expanded={!collapsed}
              aria-label={collapsed ? t("ai.briefing.expand") : t("ai.briefing.collapse")}>
              {collapsed ? <ChevronDown className="h-4 w-4" /> : <ChevronUp className="h-4 w-4" />}
            </button>
          </div>
        }
      />
      {!collapsed && (
        <div className="px-5 pb-4" aria-live="polite">
          {status && !enabled ? (
            <div className="flex flex-wrap items-center gap-3 text-sm text-fg-2">
              {t("ai.briefing.disabled")}
              <AiButton size="xs">{t("ai.briefing.generate")}</AiButton>
            </div>
          ) : s.error ? (
            <p className="text-sm text-bad">{s.error.detail}</p>
          ) : !s.text && streaming ? (
            <div className="space-y-2"><Skeleton className="h-4 w-3/4" /><Skeleton className="h-4 w-2/3" /><Skeleton className="h-4 w-1/2" /></div>
          ) : (
            <Markdown text={s.text} className="text-fg-2" cursor={<StreamCursor active={streaming} />} />
          )}
          {s.status === "done" && (
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
              <AiDisclaimer />
              <TokenChip usage={s.usage} truncated={s.truncated} />
            </div>
          )}
        </div>
      )}
    </Card>
  );
}
