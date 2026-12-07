import { useState } from "react";
import Chart, { AXIS, TOOLTIP } from "./Chart";
import { Badge, Empty, Panel, Tabs } from "./ui";
import { cents, EVIDENCE, num, pct } from "../format";
import type { Overview } from "../types";

export default function Execution({ o }: { o: Overview }) {
  const keys = Object.keys(o.execution);
  const [k, setK] = useState(keys[0] ?? "pmus_real");
  const e = o.execution[k];
  if (!e) return <Panel title="Execution quality"><Empty>No orders in this range.</Empty></Panel>;
  const c = EVIDENCE[e.evidence].color;
  const held = Object.entries(e.held_back);
  return (
    <Panel title={<>Execution quality <Badge ev={e.evidence} small /></>}
      right={keys.length > 1 && <Tabs value={k} onChange={setK} options={keys.map((x) => ({ key: x, label: o.execution[x].evidence === "real" ? "Real" : "Shadow" }))} />}>
      <div className="grid grid-cols-4 gap-2 px-4 text-[11px]">
        {[["Orders with a fill", pct(e.fill_rate)], ["Contracts filled", pct(e.fill_fraction)], ["Latency p50/p90", e.latency_ms_median == null ? "—" : `${num(e.latency_ms_median)}/${num(e.latency_ms_p90)}ms`], ["Slippage", cents(e.avg_slippage_c)]].map(([l, v]) => (
          <div key={l}><div className="label">{l}</div><div className="num mt-0.5 whitespace-nowrap text-[14px] text-ink">{v}</div></div>
        ))}
      </div>
      <div className="px-4 pt-1 text-[11px] text-muted">
        {num(e.filled)} of {num(e.orders)} orders sent got a fill ({Object.entries(e.by_status).map(([s, n]) => `${n} ${s}`).join(", ")}) ·
        contracts filled ÷ asked over orders with a known outcome
      </div>
      {e.daily.length > 1 ? (
        <Chart height={130} option={{
          grid: { left: 36, right: 12, top: 10, bottom: 20 }, tooltip: { ...TOOLTIP, trigger: "axis", valueFormatter: (v: number) => `${v.toFixed(0)}%` },
          xAxis: { type: "category", data: e.daily.map((d) => d.day.slice(5)), ...AXIS },
          yAxis: { type: "value", min: 0, max: 100, ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: "{value}%" } },
          series: [
            { name: "Orders with a fill", type: "line", data: e.daily.map((d) => d.fill_rate * 100), showSymbol: false, lineStyle: { color: c, width: 2 }, itemStyle: { color: c } },
            { name: "Contracts filled", type: "line", data: e.daily.map((d) => (d.fill_frac == null ? null : d.fill_frac * 100)), showSymbol: false, lineStyle: { color: c, width: 1, type: "dashed" }, itemStyle: { color: c } },
          ],
        }} />
      ) : <Empty>Not enough days for a chart.</Empty>}
      {held.length > 0 && (
        <div className="border-t border-line px-4 py-2 text-[11px]">
          <div className="label mb-1">Signals held back (not sent)</div>
          <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-muted">{held.map(([r, n]) => <span key={r}>{r} <span className="num text-ink">{num(n)}</span></span>)}</div>
        </div>
      )}
    </Panel>
  );
}
