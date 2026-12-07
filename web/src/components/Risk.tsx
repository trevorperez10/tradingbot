import { Badge, Bar, Empty, Panel } from "./ui";
import { num, tone, usd, utc } from "../format";
import type { Overview } from "../types";

function Row({ label, used, limit, text, warnAt = 0.8 }: { label: string; used: number; limit: number; text: string; warnAt?: number }) {
  const f = limit > 0 ? used / limit : 0;
  return (
    <div className="px-4 py-1.5 text-[11px]">
      <div className="mb-1 flex justify-between"><span className="text-muted">{label}</span><span className="num">{text}</span></div>
      <Bar frac={f} color={f >= 1 ? "#ef4444" : f >= warnAt ? "#f59e0b" : "#3b82f6"} />
    </div>
  );
}

export default function Risk({ o }: { o: Overview }) {
  const r = o.risk;
  if (!r) return <Panel title="Risk · real money"><Empty>No real-money orders.</Empty></Panel>;
  const dailyLoss = Math.max(0, -r.daily_pnl);
  const totalUsed = r.total_limit - r.total_room;
  return (
    <Panel title={<>Risk · Polymarket US <Badge ev="real" small /></>} right={r.stop_file ? <span className="text-[11px] text-neg">STOP FILE SET</span> : undefined}>
      <div className="grid grid-cols-2 gap-2 px-4 pb-1 text-[11px]">
        <div><div className="label">Today (settled)</div><div className={`num text-[15px] ${tone(r.daily_pnl)}`}>{usd(r.daily_pnl, true)}</div></div>
        <div><div className="label">Since stage 2</div><div className={`num text-[15px] ${tone(r.stage_pnl)}`}>{usd(r.stage_pnl, true)}</div></div>
      </div>
      <Row label="Daily loss stop" used={dailyLoss} limit={r.daily_limit} text={`${usd(dailyLoss)} of ${usd(r.daily_limit)}`} />
      <Row label="Final stop (settled − open − unknown)" used={Math.max(0, totalUsed)} limit={r.total_limit} text={`room ${usd(r.total_room)} of ${usd(r.total_limit)}`} />
      <Row label="Open at cost" used={r.open_cost} limit={r.open_limit} text={`${usd(r.open_cost)} of ${usd(r.open_limit)}`} />
      {r.unknown_orders > 0 && <div className="px-4 text-[11px] text-[#f59e0b]">{r.unknown_orders} order(s) of unknown outcome counted at full size: {usd(r.unknown_cost)}</div>}
      <Row label="Orders today" used={r.orders_today} limit={r.orders_limit} text={`${num(r.orders_today)} of ${num(r.orders_limit)}`} />
      <div className="mt-1 border-t border-line px-4 py-2 text-[11px] text-muted">
        <div>Max drawdown since stage 2: <span className="num text-neg">{usd(r.drawdown)}</span> (peak {usd(r.peak, true)})</div>
        <div>Sizing: {r.sizing === "first" ? `${(r.first_frac * 100).toFixed(0)}% of equity on a match's first gap` : r.sizing} · ≤ {usd(r.order_usd)} an order and a match</div>
        <div>Real orders stop {utc(r.rebate_until).slice(0, 5)} (fee rebate ends){r.last_order_ts ? ` · last order ${utc(r.last_order_ts)}` : ""}</div>
      </div>
    </Panel>
  );
}
