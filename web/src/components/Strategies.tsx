import { Badge, Panel } from "./ui";
import { num, pct, tone, usd } from "../format";
import type { Overview } from "../types";

const STATUS: Record<string, string> = {
  collecting: "text-[#60a5fa]", pass: "text-pos", lead: "text-[#2dd4bf]", stopped: "text-muted", fail: "text-neg", not_supported: "text-neg",
};

const LINK: Record<string, string> = {
  pmus_paper_hold: "#/research/pmus_paper_hold", hedged_quotes_shadow: "#/hedged", pmus_maker_subsecond: "#/research/maker", pmus_maker_kalshi_anchor: "#/research/maker",
};

export default function Strategies({ o }: { o: Overview }) {
  return (
    <Panel title="Strategies" right={<span className="text-[11px] text-muted">{o.range.label} · from experiments.toml</span>}>
      <div className="overflow-x-auto">
        <table className="t">
          <thead><tr><th>Strategy</th><th>Evidence</th><th>Status</th><th className="text-right">P&L</th><th className="text-right">ROI ± SE</th><th className="text-right">Matches</th><th className="text-right">Win rate</th></tr></thead>
          <tbody>
            {o.strategies.map((s) => (
              <tr key={s.id} title={s.summary}>
                <td className="max-w-[260px] truncate">
                  <span className={`mr-1.5 inline-block h-1.5 w-1.5 rounded-full ${s.running ? "bg-pos" : "bg-line"}`} title={s.running ? "running" : "not running"} />
                  {LINK[s.id] ? <a href={LINK[s.id]} className="text-[#60a5fa] hover:underline">{s.title}</a> : s.title}
                  {s.attribution && <div className="text-[10px] text-muted">bot positions by exact order id · excluded: {Object.entries(s.attribution.positions).filter(([k]) => k !== "bot").map(([k, n]) => `${n} ${k}`).join(", ") || "none"}</div>}
                </td>
                <td><Badge ev={s.evidence} small /></td>
                <td className={STATUS[s.status] ?? "text-muted"}>{s.status.replace(/_/g, " ")}</td>
                {s.book ? (
                  <>
                    <td className={`num text-right ${tone(s.pnl)}`}>{usd(s.pnl, true)}</td>
                    <td className="num text-right">{pct(s.roi, 1, true)} <span className="text-muted">± {pct(s.roi_se)}</span></td>
                    <td className="num text-right">{num(s.matches)}</td>
                    <td className="num text-right">{pct(s.win_rate)}</td>
                  </>
                ) : (
                  <td colSpan={4} className="text-right text-muted">{s.progress ?? "no ledger in this view"}</td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
