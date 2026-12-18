import { BarChart, LineChart, PieChart, TreemapChart } from "echarts/charts";
import { DataZoomComponent, GridComponent, LegendComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import type { EChartsCoreOption, ECElementEvent } from "echarts/core";
import { useEffect, useRef } from "react";
import { cn } from "../../lib/cn";

echarts.use([LineChart, BarChart, PieChart, TreemapChart, GridComponent, TooltipComponent, LegendComponent,
  DataZoomComponent, MarkLineComponent, CanvasRenderer]);

export type ChartClick = Pick<ECElementEvent, "name" | "dataIndex" | "seriesName" | "seriesIndex" | "value" | "data">;

/** Thin React wrapper around Apache ECharts (tree-shaken), resizes with its container. */
export function EChart({ option, onClick, onAxisClick, height = 260, className, ariaLabel }: {
  option: EChartsCoreOption; onClick?: (e: ChartClick) => void; height?: number; className?: string; ariaLabel?: string;
  /** Click anywhere in the plot area of a category x-axis → index of the nearest category. */
  onAxisClick?: (index: number) => void;
}) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const clickRef = useRef(onClick);
  const axisRef = useRef(onAxisClick);

  useEffect(() => {
    clickRef.current = onClick;
    axisRef.current = onAxisClick;
  }, [onClick, onAxisClick]);

  useEffect(() => {
    if (!el.current) return;
    const c = echarts.init(el.current, undefined, { renderer: "canvas" });
    chart.current = c;
    c.on("click", (e) => clickRef.current?.(e as ECElementEvent));
    c.getZr().on("click", (e) => {
      const pt = [e.offsetX, e.offsetY];
      if (!axisRef.current || !c.containPixel("grid", pt)) return;
      const idx = c.convertFromPixel({ gridIndex: 0 }, pt);
      const i = Array.isArray(idx) ? idx[0] : idx;
      if (typeof i === "number" && Number.isFinite(i) && i >= 0) axisRef.current(Math.round(i));
    });
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(el.current);
    return () => {
      ro.disconnect();
      c.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    chart.current?.setOption(option, { notMerge: true, lazyUpdate: true });
  }, [option]);

  return <div ref={el} role="img" aria-label={ariaLabel} className={cn("w-full", (onClick || onAxisClick) && "cursor-pointer", className)} style={{ height }} />;
}
