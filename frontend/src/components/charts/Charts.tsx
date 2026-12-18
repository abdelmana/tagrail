import type { EChartsCoreOption } from "echarts/core";
import { useMemo } from "react";
import { useI18n } from "../../i18n";
import type { BreakdownItem, Cascade, CascadeKind, CascadeStep, TrendPoint } from "../../lib/api";
import { rateColor, useChartPalette, type Palette } from "../../lib/charts";
import { fmtDate, fmtNumber, fmtSigned } from "../../lib/format";
import { EChart, type ChartClick } from "./EChart";

function axis(p: Palette) {
  return {
    axisLine: { lineStyle: { color: p.line } }, axisTick: { show: false },
    axisLabel: { color: p.fg3, fontSize: 11 }, splitLine: { lineStyle: { color: p.alpha(p.line, 0.5), type: "dashed" } },
  };
}

function tooltip(p: Palette) {
  return {
    backgroundColor: p.panel, borderColor: p.line, textStyle: { color: p.fg, fontSize: 12 },
    extraCssText: "border-radius:10px;box-shadow:0 12px 40px -16px rgba(0,0,0,.5);",
  };
}

type Extra = { name: string; color: "bad" | "ok" | "warn" | "accent"; values: (number | null)[]; axis?: "count" };
const NO_EXTRA: Extra[] = [];

/** Compliance trend; clicking a day returns its ISO date for drill-down. */
export function TrendChart({ points, onPick, extra = NO_EXTRA, height = 260 }: {
  points: TrendPoint[]; onPick?: (date: string) => void; height?: number; extra?: Extra[];
}) {
  const { t, locale } = useI18n();
  const p = useChartPalette();
  const option = useMemo<EChartsCoreOption>(() => {
    const labels = points.map((x) => fmtDate(x.date, locale, false));
    const line = (name: string, color: string, data: (number | null)[], area = false) => ({
      name, type: "line", data, smooth: 0.3, symbol: "circle", symbolSize: 8, showSymbol: points.length < 40, showAllSymbol: true, connectNulls: true,
      lineStyle: { width: 2.5, color }, itemStyle: { color, borderColor: p.panel, borderWidth: 2 },
      emphasis: { focus: "series", scale: 1.6 },
      areaStyle: area ? { color: { type: "linear", x: 0, y: 0, x2: 0, y2: 1,
        colorStops: [{ offset: 0, color: p.alpha(color, 0.28) }, { offset: 1, color: p.alpha(color, 0) }] } } : undefined,
    });
    const series: object[] = [
      line(t("command.complianceRate"), p.accent, points.map((x) => x.compliance_rate), true),
      line(t("command.score"), p.accent2, points.map((x) => x.score)),
    ];
    if (points.some((x) => x.iac_rate != null)) series.push(line(t("iac.trend"), p.warn, points.map((x) => x.iac_rate ?? null)));
    const hasCount = extra.some((e) => e.axis === "count");
    for (const e of extra) {
      series.push({ name: e.name, type: "bar", yAxisIndex: e.axis === "count" ? 1 : 0, data: e.values, barMaxWidth: 14,
        itemStyle: { color: p.alpha(p[e.color], 0.7), borderRadius: [4, 4, 0, 0] } });
    }
    return {
      animationDuration: 600,
      grid: { left: 44, right: hasCount ? 44 : 16, top: 36, bottom: points.length > 20 ? 56 : 28 },
      legend: { top: 0, right: 0, icon: "roundRect", itemWidth: 12, itemHeight: 4, textStyle: { color: p.fg2, fontSize: 11 } },
      tooltip: { trigger: "axis", ...tooltip(p), axisPointer: { type: "line", lineStyle: { color: p.alpha(p.accent, 0.5) } },
        valueFormatter: (v: number | null) => (v == null ? "—" : fmtNumber(v, locale, 1)) },
      xAxis: { type: "category", data: labels, boundaryGap: extra.length > 0, ...axis(p), splitLine: { show: false } },
      yAxis: [
        { type: "value", min: 0, max: 100, ...axis(p), axisLabel: { color: p.fg3, fontSize: 11, formatter: "{value}%" } },
        ...(hasCount ? [{ type: "value", ...axis(p), splitLine: { show: false } }] : []),
      ],
      dataZoom: points.length > 20 ? [{ type: "inside" }, { type: "slider", height: 16, bottom: 6, borderColor: p.line,
        fillerColor: p.alpha(p.accent, 0.15), handleStyle: { color: p.accent }, textStyle: { color: p.fg3 } }] : [],
      series,
    };
  }, [points, extra, p, t, locale]);
  return <EChart option={option} height={height} ariaLabel={t("command.trend")}
    onAxisClick={onPick ? (i) => { const pt = points[i]; if (pt) onPick(pt.date); } : undefined} />;
}

/** Horizontal bars: compliant / non-compliant per group (or violation count per tag). */
export function BreakdownChart({ items, mode, onPick, max = 12 }: {
  items: BreakdownItem[]; mode: "rate" | "count"; onPick?: (key: string) => void; max?: number;
}) {
  const { t, locale } = useI18n();
  const p = useChartPalette();
  const rows = useMemo(() => items.slice(0, max).reverse(), [items, max]);
  const option = useMemo<EChartsCoreOption>(() => ({
    animationDuration: 500,
    grid: { left: 8, right: 56, top: 8, bottom: 8, containLabel: true },
    tooltip: { trigger: "axis", axisPointer: { type: "shadow", shadowStyle: { color: p.alpha(p.accent, 0.08) } }, ...tooltip(p),
      formatter: (params: { dataIndex: number }[]) => {
        const it = rows[params[0]?.dataIndex ?? 0];
        if (!it) return "";
        if (mode === "count") return `<b>${it.label}</b><br/>${fmtNumber(it.count ?? 0, locale)} ${t("charts.resources")}${it.share != null ? ` · ${it.share}%` : ""}`;
        return `<b>${it.label}</b><br/>${t("charts.compliant")}: ${fmtNumber(it.compliant ?? 0, locale)}<br/>${t("charts.nonCompliant")}: ${fmtNumber(it.non_compliant ?? 0, locale)}<br/>${t("charts.rate")}: ${it.rate ?? "—"}%`;
      } },
    xAxis: { type: "value", ...axis(p), axisLabel: { show: false }, splitLine: { show: false } },
    yAxis: { type: "category", data: rows.map((r) => r.label), ...axis(p),
      axisLabel: { color: p.fg2, fontSize: 11, fontFamily: "JetBrains Mono, monospace", width: 170, overflow: "truncate" } },
    series: mode === "count" ? [{
      type: "bar", data: rows.map((r) => r.count ?? 0), barMaxWidth: 16,
      itemStyle: { color: { type: "linear", x: 0, y: 0, x2: 1, y2: 0, colorStops: [{ offset: 0, color: p.alpha(p.bad, 0.5) }, { offset: 1, color: p.bad }] }, borderRadius: [0, 6, 6, 0] },
      label: { show: true, position: "right", color: p.fg2, fontSize: 11, formatter: ({ value }: { value: number }) => fmtNumber(value, locale) },
      emphasis: { itemStyle: { color: p.bad } },
    }] : [
      { name: t("charts.compliant"), type: "bar", stack: "s", data: rows.map((r) => r.compliant ?? 0), barMaxWidth: 16,
        itemStyle: { color: p.alpha(p.ok, 0.75) } },
      { name: t("charts.nonCompliant"), type: "bar", stack: "s", barMaxWidth: 16,
        data: rows.map((r) => ({ value: r.non_compliant ?? 0, itemStyle: { color: p.alpha(rateColor(p, r.rate) === p.ok ? p.warn : p.bad, 0.85), borderRadius: [0, 6, 6, 0] } })),
        label: { show: true, position: "right", color: p.fg2, fontSize: 11,
          formatter: ({ dataIndex }: { dataIndex: number }) => (rows[dataIndex]?.rate != null ? `${rows[dataIndex].rate}%` : "") } },
    ],
  }), [rows, mode, p, t, locale]);
  return <EChart option={option} height={Math.max(120, rows.length * 30 + 20)}
    onClick={onPick ? (e: ChartClick) => { const it = rows[e.dataIndex]; if (it) onPick(it.key); } : undefined} />;
}

/** Donut with clickable slices. */
export function DonutChart({ slices, onPick, height = 200, center }: {
  slices: { key: string; label: string; value: number; color: string }[]; onPick?: (key: string) => void; height?: number; center?: string;
}) {
  const p = useChartPalette();
  const option = useMemo<EChartsCoreOption>(() => ({
    animationDuration: 600,
    tooltip: { trigger: "item", ...tooltip(p), formatter: "{b}: {c} ({d}%)" },
    title: undefined,
    graphic: undefined,
    series: [{
      type: "pie", radius: ["58%", "82%"], avoidLabelOverlap: true, padAngle: 2,
      itemStyle: { borderRadius: 6, borderColor: p.panel, borderWidth: 2 },
      label: { show: !!center, position: "center", formatter: () => center ?? "", color: p.fg, fontSize: 18, fontWeight: 600 },
      emphasis: { scale: true, scaleSize: 6, label: { show: true, formatter: "{b}\n{d}%", fontSize: 13, color: p.fg } },
      data: slices.filter((s) => s.value > 0).map((s) => ({ name: s.label, value: s.value, itemStyle: { color: s.color }, key: s.key })),
    }],
  }), [slices, p, center]);
  return <EChart option={option} height={height}
    onClick={onPick ? (e: ChartClick) => { const d = e.data as { key?: string } | undefined; if (d?.key) onPick(d.key); } : undefined} />;
}

/** Horizontal waterfall of the compliance rate A → B; clicking a step for which `drillable` is true returns its kind. */
export function CascadeChart({ cascade, label, drillable, note, onPick }: {
  cascade: Cascade; label: (kind: CascadeKind) => string; drillable: (kind: CascadeKind) => boolean;
  note?: (step: CascadeStep) => string | undefined; onPick?: (kind: CascadeKind) => void;
}) {
  const { t, locale } = useI18n();
  const p = useChartPalette();
  const { steps } = cascade;
  const option = useMemo<EChartsCoreOption>(() => {
    const bars: { from: number; to: number; s: CascadeStep }[] = [];
    for (const s of steps) {
      const from = bars.length ? bars[bars.length - 1].to : cascade.a.rate;
      bars.push({ from, to: from + s.d_rate, s });
    }
    const all = [cascade.a.rate, cascade.b.rate, ...bars.map((b) => b.to)];
    const lo = Math.min(...all);
    const hi = Math.max(...all);
    const pad = Math.max(0.2, (hi - lo) * 0.1);
    const min = Math.max(0, Math.floor((lo - pad) * 10) / 10);
    const max = Math.min(100, Math.ceil((hi + pad) * 10) / 10);
    const minWidth = (max - min) * 0.004;
    const color = (s: CascadeStep) => (s.kind === "other" ? p.alpha(p.fg3, 0.5) : s.d_rate >= 0 ? p.ok : p.bad);
    const stepLabel = (v: number) => (Math.round(v * 100) === 0 ? t("insights.compare.cascade.tiny") : t("insights.compare.cascade.pt", { v: fmtSigned(v, locale, 2) }));
    const rate = (v: number) => `${fmtNumber(v, locale, 2)} %`;
    const base = [0, ...bars.map((b) => Math.min(b.from, b.to)), 0];
    const delta = [
      { value: cascade.a.rate, itemStyle: { color: p.alpha(p.fg3, 0.6) }, label: { formatter: rate(cascade.a.rate) } },
      ...bars.map((b) => ({ value: Math.max(Math.abs(b.s.d_rate), minWidth), itemStyle: { color: color(b.s) },
        label: { formatter: stepLabel(b.s.d_rate) } })),
      { value: cascade.b.rate, itemStyle: { color: p.accent }, label: { formatter: rate(cascade.b.rate) } },
    ];
    return {
      animationDuration: 500,
      grid: { left: 8, right: 72, top: 8, bottom: 8, containLabel: true },
      tooltip: { trigger: "item", ...tooltip(p), formatter: ({ dataIndex }: { dataIndex: number }) => {
        if (dataIndex === 0) return `<b>${t("insights.compare.cascade.start")}</b><br/>${rate(cascade.a.rate)}`;
        const s = steps[dataIndex - 1];
        if (!s) return `<b>${t("insights.compare.cascade.end")}</b><br/>${rate(cascade.b.rate)}`;
        const extra = note?.(s) ?? (drillable(s.kind) ? t("insights.compare.cascade.clickHint") : "");
        return [
          `<b>${label(s.kind)}</b>`,
          t("insights.compare.cascade.tooltip", { n: fmtNumber(s.events, locale), t: fmtSigned(s.d_total, locale), c: fmtSigned(s.d_compliant, locale) }),
          t("insights.compare.cascade.contribution", { v: fmtSigned(s.d_rate, locale, 2) }),
          extra ? `<span style="opacity:.7">${extra}</span>` : "",
        ].filter(Boolean).join("<br/>");
      } },
      xAxis: { type: "value", min, max, ...axis(p),
        axisLabel: { color: p.fg3, fontSize: 11, showMinLabel: false, showMaxLabel: false, formatter: (v: number) => `${fmtNumber(v, locale, 1)} %` },
        splitLine: { lineStyle: { color: p.alpha(p.line, 0.4) } } },
      yAxis: { type: "category", inverse: true, ...axis(p), splitLine: { show: false },
        data: [t("insights.compare.cascade.start"), ...steps.map((s) => label(s.kind)), t("insights.compare.cascade.end")],
        axisLabel: { color: p.fg2, fontSize: 11, width: 140, overflow: "truncate" } },
      series: [
        { type: "bar", stack: "w", silent: true, itemStyle: { color: "transparent" }, data: base, barWidth: 14 },
        { type: "bar", stack: "w", barWidth: 14, data: delta, itemStyle: { borderRadius: 3 },
          label: { show: true, position: "right", color: p.fg2, fontSize: 11, fontFamily: "JetBrains Mono, monospace" } },
      ],
    };
  }, [cascade, steps, p, t, locale, label, drillable, note]);
  return (
    <>
      <EChart option={option} height={Math.max(180, 30 * (steps.length + 2) + 40)}
        ariaLabel={t("insights.compare.cascade.aria", { a: fmtNumber(cascade.a.rate, locale, 2), b: fmtNumber(cascade.b.rate, locale, 2) })}
        onClick={onPick ? (e: ChartClick) => {
          const s = e.seriesIndex === 1 ? steps[e.dataIndex - 1] : undefined;
          if (s && drillable(s.kind)) onPick(s.kind);
        } : undefined} />
      <ul className="sr-only">
        {steps.map((s) => <li key={s.kind}>{label(s.kind)} : {t("insights.compare.cascade.pt", { v: fmtSigned(s.d_rate, locale, 2) })}</li>)}
      </ul>
    </>
  );
}
