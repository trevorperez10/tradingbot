import { useMemo, useState } from "react";
import Chart, { AXIS, TOOLTIP } from "./Chart";
import { Badge, Empty, Panel, Tabs } from "./ui";
import { EVIDENCE, pct, usd } from "../format";
import type { Overview } from "../types";

type Metric = "pnl" | "roi" | "win" | "settled";
const METRICS: { key: Metric; label: string }[] = [
  { key: "pnl", label: "P&L" }, { key: "roi", label: "ROI %" }, { key: "win", label: "Win rate" }, { key: "settled", label: "Settled" },
];
// The retired Kalshi bot's real book shares the real-money colour, drawn dotted so the two never read as one line.
const DOTTED = new Set(["kalshi_lag_real"]);

export default function Performance({ o }: { o: Overview }) {
  const [m, setM] = useState<Metric>("pnl");
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const series = o.performance.filter((s) => s.points.length);
  const days = useMemo(() => Array.from(new Set(series.flatMap((s) => s.points.map((p) => p.day)))).sort(), [series]);
  const option = useMemo(() => {
    const val = (p: (typeof series)[0]["points"][0]) =>
      m === "pnl" ? p.cum_pnl : m === "roi" ? (p.cum_roi ?? null) && p.cum_roi! * 100 : m === "win" ? (p.cum_win_rate ?? null) && p.cum_win_rate! * 100 : p.cum_matches;
    return {
      grid: { left: 48, right: 16, top: 12, bottom: 24 },
      tooltip: { ...TOOLTIP, trigger: "axis", valueFormatter: (v: number) => v == null ? "—" : m === "pnl" ? usd(v, true) : m === "settled" ? String(v) : `${v.toFixed(1)}%` },
      xAxis: { type: "category", data: days, ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (d: string) => d.slice(5) } },
      yAxis: { type: "value", ...AXIS, scale: m === "win", axisLabel: { ...AXIS.axisLabel, formatter: (v: number) => m === "pnl" ? `$${v}` : m === "settled" ? v : `${v}%` } },
      series: series.filter((s) => !hidden.has(s.key)).map((s) => {
        const by = new Map(s.points.map((p) => [p.day, val(p)]));
        let last: number | null = null;
        const data = days.map((d) => { if (by.has(d)) last = by.get(d) ?? null; return d < s.points[0].day ? null : last; });
        const c = EVIDENCE[s.evidence].color;
        return { name: s.label, type: "line", data, showSymbol: false, connectNulls: false, step: false,
          lineStyle: { color: c, width: 2, type: DOTTED.has(s.key) ? "dotted" : "solid" }, itemStyle: { color: c },
          markLine: m === "pnl" ? { silent: true, symbol: "none", lineStyle: { color: "#2a3445" }, data: [{ yAxis: 0 }], label: { show: false } } : undefined };
      }),
    };
  }, [series, days, m, hidden]);

  return (
    <Panel title="Performance" right={<Tabs value={m} options={METRICS} onChange={setM} />} className="h-full">
      <div className="flex flex-wrap gap-x-4 gap-y-1 px-4 text-[11px]">
        {o.performance.map((s) => {
          const last = s.points[s.points.length - 1];
          const off = hidden.has(s.key);
          return (
            <button key={s.key} onClick={() => setHidden((h) => { const n = new Set(h); n.has(s.key) ? n.delete(s.key) : n.add(s.key); return n; })}
              className={`flex items-center gap-1.5 ${off ? "opacity-40" : ""}`} disabled={!s.points.length}>
              <span className="h-0.5 w-4" style={{ background: EVIDENCE[s.evidence].color, borderTop: DOTTED.has(s.key) ? "2px dotted" : undefined }} />
              <span className="text-muted">{s.label}</span>
              <span className="num text-ink">{last ? (m === "pnl" ? usd(last.cum_pnl, true) : m === "roi" ? pct(last.cum_roi, 1, true) : m === "win" ? pct(last.cum_win_rate) : last.cum_matches) : "no settled data"}</span>
            </button>
          );
        })}
      </div>
      {series.length ? <Chart height={230} option={option} /> : <Empty>Nothing settled in this range.</Empty>}
      <div className="border-t border-line px-4 py-2 text-[11px] text-muted">
        Running totals of settled positions from the start of the range, by settlement day (UTC). Each line is one book; books are never added together.
      </div>
      {o.backtests.length > 0 && (
        <details className="border-t border-line px-4 py-2 text-[11px]">
          <summary className="flex cursor-pointer items-center gap-2 text-muted"><Badge ev="historical_backtest" small /> {o.backtests.length} historical backtests that passed or left a lead (reference only, no daily series)</summary>
          <ul className="mt-2 space-y-1.5">
            {o.backtests.map((b) => (
              <li key={b.id}><span className="text-ink">{b.title}</span> <span className="text-muted">· {b.status.replace(/_/g, " ")}{b.date ? ` · ${b.date}` : ""}</span>
                <div className="text-muted">{b.summary}</div></li>
            ))}
          </ul>
        </details>
      )}
    </Panel>
  );
}
