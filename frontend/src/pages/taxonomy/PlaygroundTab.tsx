import { useMutation } from "@tanstack/react-query";
import { Beaker, Play } from "lucide-react";
import { useState } from "react";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Card, CardHeader } from "../../components/ui/Card";
import { ScoreRing } from "../../components/ui/Charts";
import { Field, Input, Textarea } from "../../components/ui/Field";
import { EmptyState, ErrorState } from "../../components/ui/States";
import { ChangeList } from "../../components/ui/Tags";
import { useI18n, type TKey } from "../../i18n";
import { api } from "../../lib/api";
import { severityTone } from "../../lib/tones";

function parseTags(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of text.split("\n")) {
    const idx = line.indexOf("=");
    if (idx > 0) out[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
  }
  return out;
}

export function PlaygroundTab() {
  const { t } = useI18n();
  const [type, setType] = useState("ec2:instance");
  const [text, setText] = useState("env=PRD\nOwner=Team@Example.com\nApplication=checkout");
  const run = useMutation({ mutationFn: () => api.taxonomy.evaluate(type.trim().toLowerCase(), parseTags(text)) });

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card>
        <CardHeader icon={<Beaker className="h-4 w-4" />} title={t("playground.title")} subtitle={t("playground.subtitle")} />
        <div className="space-y-4 p-5">
          <Field label={t("playground.type")} hint={t("playground.typeHint")}><Input className="font-mono" value={type} onChange={(e) => setType(e.target.value)} /></Field>
          <Field label={t("playground.tags")} hint={t("playground.tagsHint")}><Textarea className="min-h-[220px] font-mono text-xs" value={text} onChange={(e) => setText(e.target.value)} /></Field>
          <Button variant="primary" icon={<Play className="h-4 w-4" />} loading={run.isPending} onClick={() => run.mutate()}>{t("playground.run")}</Button>
        </div>
      </Card>
      <Card>
        {run.isError ? <ErrorState error={run.error} /> : !run.data ? (
          <EmptyState icon={<Beaker />} title={t("playground.empty")} description={t("playground.emptyText")} />
        ) : (
          <div className="p-5">
            <div className="flex items-center gap-6">
              <ScoreRing value={run.data.score} size={120} stroke={10} label={t("command.score")} />
              <div>
                <Badge tone={run.data.compliant ? "ok" : "bad"} dot>{run.data.compliant ? t("inventory.compliant") : t("inventory.nonCompliant")}</Badge>
                <p className="mt-2 text-sm text-fg-2">{t("playground.summary", { v: run.data.violations.length, f: run.data.fixes.length })}</p>
              </div>
            </div>
            {run.data.violations.length > 0 && (
              <ul className="mt-6 space-y-2">
                {run.data.violations.map((v, i) => (
                  <li key={i} className="flex items-start gap-2 rounded-lg bg-panel-2/40 p-2.5 text-xs">
                    <Badge tone={severityTone(v.severity)}>{t(`violation.${v.code}` as TKey)}</Badge>
                    <span className="text-fg-2">{v.message}</span>
                  </li>
                ))}
              </ul>
            )}
            {run.data.fixes.length > 0 && (
              <div className="mt-6">
                <div className="label mb-2">{t("playground.fixes")}</div>
                <ChangeList changes={run.data.fixes} />
              </div>
            )}
          </div>
        )}
      </Card>
    </div>
  );
}
