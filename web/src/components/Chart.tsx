import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { BarChart, LineChart } from "echarts/charts";
import { GridComponent, LegendComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { EChartsCoreOption } from "echarts/core";

echarts.use([LineChart, BarChart, GridComponent, TooltipComponent, LegendComponent, MarkLineComponent, CanvasRenderer]);

export const AXIS = {
  axisLine: { lineStyle: { color: "#2a3445" } },
  axisLabel: { color: "#7b8698", fontSize: 10 },
  splitLine: { lineStyle: { color: "#1c2431" } },
  axisTick: { show: false },
};
export const TOOLTIP = { backgroundColor: "#161d2a", borderColor: "#2a3445", textStyle: { color: "#d8dee9", fontSize: 11 } };

export default function Chart({ option, height = 220 }: { option: EChartsCoreOption; height?: number }) {
  const el = useRef<HTMLDivElement>(null);
  const inst = useRef<echarts.ECharts | null>(null);
  useEffect(() => {
    if (!el.current) return;
    inst.current = echarts.init(el.current, undefined, { renderer: "canvas" });
    const ro = new ResizeObserver(() => inst.current?.resize());
    ro.observe(el.current);
    return () => { ro.disconnect(); inst.current?.dispose(); };
  }, []);
  useEffect(() => { inst.current?.setOption(option, true); }, [option]);
  return <div ref={el} style={{ height }} />;
}
