import Chart, { AXIS, TOOLTIP } from "./Chart";
import { Badge, Bar, Empty, Panel } from "./ui";
import { EVIDENCE, num, pct, tone, usd } from "../format";
import type { Overview } from "../types";

export default function Prematch({ o }: { o: Overview }) {
  const p = o.prematch;
  if (!p) return <Panel title="Polymarket US · pre-match"><Empty>No pre-match paper account in this database.</Empty></Panel>;
  const c = EVIDENCE.paper.color;
  const v = p.verdict;
  const f = p.filters;
  return (
    <Panel title={<>Polymarket US · pre-match <Badge ev="paper" small /></>} right={v && <span className="text-[11px] uppercase text-[#60a5fa]">{v.state}</span>}>
      <div className="grid grid-cols-3 gap-2 px-4 text-[11px]">
        <div><div className="label">P&L ({o.range.label.toLowerCase()})</div><div className={`num text-[15px] ${tone(p.pnl)}`}>{usd(p.pnl, true)}</div></div>
        <div><div className="label">ROI ± SE</div><div className="num text-[15px]">{pct(p.roi, 1, true)} <span className="text-[11px] text-muted">± {pct(p.roi_se)}</span></div></div>
        <div><div className="label">Open</div><div className="num text-[15px]">{num(p.open_matches)} <span className="text-[11px] text-muted">{usd(p.open_cost)}</span></div></div>
      </div>
      {v && (
        <div className="px-4 pt-2 text-[11px] text-muted">
          <div className="mb-1 flex justify-between"><span>Fixed rule: {v.matches} settled matches, next look at {v.next_look ?? "—"}</span><span>day {v.days.toFixed(1)} of {v.max_days}</span></div>
          <Bar frac={v.matches / (v.next_look ?? v.looks[v.looks.length - 1])} color={c} />
        </div>
      )}
      {p.edges?.length ? (
        <Chart height={120} option={{
          grid: { left: 32, right: 8, top: 14, bottom: 20 }, tooltip: { ...TOOLTIP, trigger: "axis" }, legend: { show: false },
          xAxis: { type: "category", data: p.edges.map((e) => `${(e.lo * 100).toFixed(0)}%`), ...AXIS, name: "", axisLabel: { ...AXIS.axisLabel, interval: 3 } },
          yAxis: { type: "value", ...AXIS },
          series: [
            { name: "Signals", type: "bar", stack: undefined, data: p.edges.map((e) => e.signals), itemStyle: { color: c + "55" }, barGap: "-100%" },
            { name: "Filled", type: "bar", data: p.edges.map((e) => e.filled), itemStyle: { color: c } },
          ],
        }} />
      ) : <Empty>No pre-match signals yet.</Empty>}
      <div className="px-4 pb-1 text-center text-[10px] text-muted">Edge after fee at signal (all pre-match signals; last bin 20%+). Light: signalled · solid: filled</div>
      <div className="border-t border-line px-4 py-2 text-[11px] text-muted">
        <div className="label mb-1">Entry rule (frozen Dec 1 2026)</div>
        edge ≥ {pct(f.min_edge, 0)} · side ≥ {pct(f.min_side_fair, 0)} · global spread ≤ {(f.max_global_spread * 100).toFixed(0)}¢ · US spread ≤ {(f.max_us_spread * 100).toFixed(0)}¢ ·
        fill {f.fill_window_s[0]}–{f.fill_window_s[1]}s later · {f.cooldown_s / 60} min per side · ≤ {f.max_fills_per_side} fills a side · ${f.match_cap_usd} a match
      </div>
    </Panel>
  );
}
