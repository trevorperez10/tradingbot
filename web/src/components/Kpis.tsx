import Chart from "./Chart";
import { Badge } from "./ui";
import { cents, EVIDENCE, isNum, num, pct, tone, usd, utc } from "../format";
import type { Book, Overview } from "../types";

function Tile({ label, value, sub, valueClass = "", children }: { label: string; value: string; sub?: React.ReactNode; valueClass?: string; children?: React.ReactNode }) {
  return (
    <div className="panel flex min-w-0 flex-col justify-between px-4 py-3">
      <div className="label">{label}</div>
      <div className="flex items-end justify-between gap-2">
        <div>
          <div className={`num mt-1 text-[22px] font-semibold leading-tight ${valueClass}`}>{value}</div>
          {sub && <div className="mt-0.5 text-[11px] text-muted">{sub}</div>}
        </div>
        {children}
      </div>
    </div>
  );
}

function Spark({ b }: { b: Book }) {
  if (b.spark.length < 2) return null;
  const color = EVIDENCE[b.evidence].color;
  return (
    <div className="w-[96px]">
      <Chart height={40} option={{
        grid: { left: 0, right: 0, top: 4, bottom: 4 }, xAxis: { type: "category", show: false, data: b.spark.map((_, i) => i) }, yAxis: { type: "value", show: false, scale: true },
        series: [{ type: "line", data: b.spark, showSymbol: false, lineStyle: { color, width: 1.5 }, areaStyle: { color: color + "22" } }],
      }} />
    </div>
  );
}

export default function Kpis({ o, book, setBook }: { o: Overview; book: string; setBook: (k: string) => void }) {
  const books = Object.values(o.kpis);
  const b = o.kpis[book] ?? books[0];
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-[12px]">
        <span className="text-muted">KPIs for</span>
        {books.map((x) => (
          <button key={x.key} onClick={() => setBook(x.key)}
            className={`rounded-md border px-2 py-1 ${x.key === b?.key ? "border-[#3b82f6]/60 bg-panel2 text-ink" : "border-line text-muted hover:text-ink"}`}>
            {x.label}
          </button>
        ))}
        {b && <Badge ev={b.evidence} />}
        {b?.key === "pmus_real" && o.real_earlier_stages && (
          <span className="text-[11px] text-muted">
            Since {utc(o.real_earlier_stages.until_ts).slice(0, 11)} UTC. Not included: {o.real_earlier_stages.label} ({utc(o.real_earlier_stages.first_ts).slice(0, 11)}–{utc(o.real_earlier_stages.until_ts, false).slice(0, 5)} UTC, flat $5 orders)
            {" "}<span className={tone(o.real_earlier_stages.pnl)}>{usd(o.real_earlier_stages.pnl, true)}</span> on {o.real_earlier_stages.matches} matches
          </span>
        )}
      </div>
      {!b ? <div className="panel p-4 text-[12px] text-muted">No trading books found in the database.</div> : (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
          <Tile label="Net P&L (settled)" value={usd(b.pnl, true)} valueClass={tone(b.pnl)}
            sub={<>ROI {pct(b.roi, 1, true)} ± {pct(b.roi_se)} · {b.matches} matches{isNum(b.prior_pnl) && <> · {o.range.key === "today" ? "yesterday to this time" : "previous period"} {usd(b.prior_pnl, true)}</>}</>}>
            <Spark b={b} />
          </Tile>
          <Tile label="Win rate" value={pct(b.win_rate)}
            sub={isNum(b.expected_win_rate) ? <>priced {pct(b.expected_win_rate)} · {b.wins}W {b.losses}L positions</> : <>{b.wins}W {b.losses}L positions{b.voids ? ` · ${b.voids} void` : ""}</>} />
          <Tile label="Avg edge at signal" value={pct(b.avg_edge, 1, true)}
            sub={isNum(b.avg_edge) ? "claimed vs global, cost-weighted" : "not recorded for this book"} />
          <Tile label="Avg slippage" value={cents(b.avg_slippage_c)}
            sub={isNum(b.avg_slippage_c) ? "fill vs ask, per contract" : "not recorded for this book"} />
          <Tile label="Open positions" value={num(b.open_matches)} sub={<>{usd(b.open_cost)} at cost</>} />
          <Tile label="Active strategies" value={num(o.active.running)}
            sub={Object.entries(o.active.by_evidence).map(([k, v]) => `${v} ${k.replace("_", " ")}`).join(" · ") || "none"} />
        </div>
      )}
      {b && (
        <div className="mt-1.5 text-[11px] text-muted">
          Fees: {b.fee_basis}{isNum(b.fees) && <> · {usd(b.fees)} on settled positions</>}
          {b.key === "pmus_real" && o.rebates && <> · rebates received so far (account-wide, not in P&L): {usd(o.rebates.total)}</>}
        </div>
      )}
    </div>
  );
}
