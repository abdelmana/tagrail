import { BookOpenCheck, Bot, Diamond, History, Layers, Network, Pencil, Quote, Ruler, ShieldCheck, Sparkles, TrendingDown } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useI18n, type TKey } from "../../i18n";
import { useAi } from "../../lib/ai-context";
import { evidenceText } from "../../lib/ai-format";
import type { Evidence, ProposalSource, TokenUsage } from "../../lib/api";
import { useAuth } from "../../lib/auth-context";
import { cn } from "../../lib/cn";
import { fmtCompact } from "../../lib/format";
import { Badge } from "../ui/Badge";
import { Button, type ButtonProps } from "../ui/Button";

const SOURCE: Record<ProposalSource, { tone: "neutral" | "accent" | "violet" | "info"; icon: typeof Ruler }> = {
  rule: { tone: "neutral", icon: Ruler },
  neighbour: { tone: "accent", icon: Network },
  ai: { tone: "violet", icon: Sparkles },
  manual: { tone: "info", icon: Pencil },
  skill: { tone: "info", icon: BookOpenCheck },
  hybrid: { tone: "violet", icon: Layers },
  regression_revert: { tone: "info", icon: History },
};

export function SourceBadge({ source }: { source: ProposalSource }) {
  const { t } = useI18n();
  const s = SOURCE[source] ?? SOURCE.rule;
  return (
    <Badge tone={s.tone}>
      <s.icon className="h-3 w-3" /> {t(`ai.source.${source}` as TKey)}
    </Badge>
  );
}

export function ConfidenceBar({ value, className }: { value: number; className?: string }) {
  const { t } = useI18n();
  const pct = Math.round(value * 100);
  const tone = value >= 0.85 ? "bg-ok" : value >= 0.6 ? "bg-warn" : "bg-bad";
  return (
    <div className={cn("flex min-w-[96px] items-center gap-2", className)} title={t("ai.confidence")}>
      <div className="h-1 flex-1 overflow-hidden rounded-full bg-line" role="meter" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label={t("ai.confidence")}>
        <div className={cn("h-full rounded-full", tone)} style={{ width: `${pct}%` }} />
      </div>
      <span className="w-9 text-right font-mono text-2xs text-fg-2">{pct}%</span>
      {value < 0.6 && <span className="text-2xs font-medium text-bad">{t("ai.toCheck")}</span>}
    </div>
  );
}

export function EvidenceList({ evidence, max = 3 }: { evidence?: Evidence[]; max?: number }) {
  const { t } = useI18n();
  const [all, setAll] = useState(false);
  if (!evidence?.length) return null;
  const shown = all ? evidence : evidence.slice(0, max);
  return (
    <ul className="mt-1.5 space-y-0.5">
      {shown.map((e, i) => (
        <li key={i} className="flex gap-1.5 text-2xs text-fg-2">
          <Quote className="mt-0.5 h-3 w-3 shrink-0 text-fg-3" />
          <span>{evidenceText(e, t)}</span>
        </li>
      ))}
      {!all && evidence.length > max && (
        <li><button type="button" className="text-2xs text-accent hover:underline" onClick={() => setAll(true)}>{t("ai.moreEvidence", { n: evidence.length - max })}</button></li>
      )}
    </ul>
  );
}

export function TokenChip({ usage, saved, truncated, className }: { usage?: TokenUsage | null; saved?: number; truncated?: boolean; className?: string }) {
  const { t, locale } = useI18n();
  const used = (usage?.input ?? 0) + (usage?.output ?? 0) + (usage?.cache_write ?? 0);
  return (
    <span className={cn("inline-flex items-center gap-2 text-2xs text-fg-3", className)}>
      {truncated && <span className="text-warn" title={t("ai.truncatedHint")}>{t("ai.truncated")} ·</span>}
      <span className="inline-flex items-center gap-1" title={t("ai.tokensUsed")}>
        <Diamond className="h-3 w-3" /> {t("ai.tokens", { n: fmtCompact(used, locale) })}
      </span>
      {!!usage?.cache_read && <span title={t("ai.cacheHit")}>· {t("ai.cached", { n: fmtCompact(usage.cache_read, locale) })}</span>}
      {!!saved && (
        <span className="inline-flex items-center gap-1 text-ok" title={t("ai.savedHint")}>
          <TrendingDown className="h-3 w-3" /> {t("ai.saved", { n: fmtCompact(saved, locale) })}
        </span>
      )}
    </span>
  );
}

export function AiDisclaimer({ className }: { className?: string }) {
  const { t } = useI18n();
  return (
    <p className={cn("flex items-center gap-1.5 text-2xs text-fg-3", className)}>
      <ShieldCheck className="h-3 w-3" /> {t("ai.disclaimer")}
    </p>
  );
}

/** AI trigger: violet, Sparkles, gated by the AI configuration (popover with a CTA when disabled). */
export function AiButton({ children, icon, requireLlm = true, ...rest }: ButtonProps & { requireLlm?: boolean; children?: ReactNode }) {
  const { t } = useI18n();
  const { enabled } = useAi();
  const { can } = useAuth();
  const [hint, setHint] = useState(false);
  if (requireLlm && !enabled) {
    return (
      <span className="relative inline-flex">
        <Button {...rest} variant="aiSoft" className={cn(rest.className, "opacity-60")} disabled={false} loading={false}
          icon={icon ?? <Sparkles className="h-4 w-4" />} onClick={() => setHint((h) => !h)} title={t("ai.notConfigured")}>
          {children}
        </Button>
        {hint && (
          <span className="absolute right-0 top-full z-30 mt-2 w-64 rounded-xl border border-line-strong bg-panel p-3 text-left text-xs text-fg-2 shadow-2xl">
            <span className="mb-2 flex items-center gap-1.5 font-medium text-fg"><Bot className="h-3.5 w-3.5 text-accent-2" /> {t("ai.notConfigured")}</span>
            {can("settings:write") ? (
              <Link to="/app/settings?tab=ai" className="font-medium text-accent-2 hover:underline">{t("ai.configure")}</Link>
            ) : t("ai.askAdmin")}
          </span>
        )}
      </span>
    );
  }
  return <Button variant="ai" icon={icon ?? <Sparkles className="h-4 w-4" />} {...rest}>{children}</Button>;
}

export function StreamCursor({ active }: { active: boolean }) {
  return active ? <span className="ml-0.5 inline-block h-3.5 w-1.5 translate-y-0.5 animate-pulse rounded-sm bg-accent-2" /> : null;
}
