import { Badge, Empty, Panel } from "./ui";
import { ago, pct, price } from "../format";
import type { Overview } from "../types";

export default function Markets({ o }: { o: Overview }) {
  const m = o.markets;
  return (
    <Panel title={<>Live markets · Polymarket US vs global <Badge ev="price_log" small /></>} right={<span className="text-[11px] text-muted">{m.length} in play</span>}>
      {!m.length ? <Empty>No linked match is in play right now (quotes from the last 30s).</Empty> : (
        <div className="max-h-[300px] overflow-auto">
          <table className="t">
            <thead className="sticky top-0 bg-panel"><tr><th>Match</th><th>Game</th><th className="text-right">Global mid</th><th className="text-right">US bid / ask</th><th className="text-right">US spread</th><th className="text-right">Best gap</th><th>Side</th><th className="text-right">Age</th></tr></thead>
            <tbody>
              {m.map((r) => (
                <tr key={r.cid}>
                  <td className="max-w-[220px] truncate" title={r.title}>{r.team0} <span className="text-muted">vs</span> {r.team1}</td>
                  <td className="uppercase text-muted">{r.game}</td>
                  <td className="num text-right">{price(r.global_mid)}</td>
                  <td className="num text-right">{price(r.us_bid)} / {price(r.us_ask)}</td>
                  <td className="num text-right">{r.us_spread_c == null ? "—" : `${r.us_spread_c.toFixed(0)}¢`}</td>
                  <td className={`num text-right ${r.best_edge != null && r.best_edge >= 0.04 ? "text-pos" : ""}`}>{pct(r.best_edge, 1, true)}</td>
                  <td className="max-w-[120px] truncate text-muted">{r.best_side ?? "—"}</td>
                  <td className="num text-right text-muted">{ago(r.age_s)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="border-t border-line px-4 py-2 text-[11px] text-muted">Prices for the first-listed team (global outcome 0). Gap = global mid over the US ask after the fee, for whichever team is cheaper on US; the trader's rule also needs spreads and side ≥ 35%.</div>
    </Panel>
  );
}
