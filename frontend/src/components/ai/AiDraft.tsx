import { Check, RotateCcw, Sparkles, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { useI18n } from "../../i18n";
import { useAi } from "../../lib/ai-context";
import { useAiStream } from "../../lib/useAiStream";
import { Button } from "../ui/Button";
import { Textarea } from "../ui/Field";
import { AiButton, AiDisclaimer, StreamCursor, TokenChip } from "./kit";
import { Markdown } from "./Markdown";

/** Streams an AI draft into a violet box; nothing is saved until the user accepts (and may edit) it. */
export function AiDraft({ path, query, label, onAccept, editable = true, markdown = false }: {
  path: string;
  query?: Record<string, string | number | boolean>;
  label: string;
  onAccept?: (text: string) => Promise<unknown> | void;
  editable?: boolean;
  markdown?: boolean;
}) {
  const { t } = useI18n();
  const { enabled } = useAi();
  const s = useAiStream();
  const [edited, setEdited] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const text = edited ?? s.text;

  if (s.status === "idle") {
    return <AiButton size="xs" variant="aiSoft" onClick={() => void s.start(path, query)}>{label}</AiButton>;
  }
  const streaming = s.status === "streaming";
  return (
    <div className="rounded-xl border border-accent-2/35 bg-accent-2/5 p-3" aria-live="polite">
      <div className="mb-2 flex items-center gap-1.5 text-2xs font-medium text-accent-2">
        <Sparkles className="h-3.5 w-3.5" /> {t("ai.draft.title")}
        {s.cached && <span className="text-fg-3">· {t("ai.draft.cached")}</span>}
      </div>
      {s.error ? (
        <div className="text-xs text-bad">
          {s.error.detail}
          {s.error.code === "unavailable" && enabled === false && (
            <Link to="/app/settings?tab=ai" className="ml-2 text-accent-2 hover:underline">{t("ai.configure")}</Link>
          )}
        </div>
      ) : streaming || !editable || !onAccept ? (
        markdown ? <Markdown text={text} cursor={<StreamCursor active={streaming} />} />
          : <p className="whitespace-pre-wrap text-sm text-fg">{text}<StreamCursor active={streaming} /></p>
      ) : (
        <Textarea className="min-h-[90px] text-sm" value={text} onChange={(e) => setEdited(e.target.value)} aria-label={t("ai.draft.title")} />
      )}
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {streaming ? (
          <Button size="xs" variant="ghost" onClick={s.stop}>{t("copilot.stop")}</Button>
        ) : (
          <>
            {onAccept && !s.error && text.trim() && (
              <Button size="xs" variant="ai" icon={<Check className="h-3.5 w-3.5" />} loading={saving} onClick={async () => {
                setSaving(true);
                try {
                  await onAccept(text.trim());
                  s.reset();
                  setEdited(null);
                } finally {
                  setSaving(false);
                }
              }}>{t("ai.draft.accept")}</Button>
            )}
            <Button size="xs" variant="ghost" icon={<RotateCcw className="h-3.5 w-3.5" />} onClick={() => { setEdited(null); void s.start(path, { ...query, refresh: true }); }}>
              {t("ai.draft.regenerate")}
            </Button>
            <Button size="xs" variant="ghost" icon={<X className="h-3.5 w-3.5" />} onClick={() => { s.reset(); setEdited(null); }}>{t("ai.draft.reject")}</Button>
          </>
        )}
        <TokenChip usage={s.usage} className="ml-auto" />
      </div>
      {!streaming && <AiDisclaimer className="mt-2" />}
    </div>
  );
}
