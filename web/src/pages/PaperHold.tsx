import { useState } from "react";
import Chart, { AXIS, TOOLTIP } from "../components/Chart";
import { Badge, Empty, Panel, Tabs } from "../components/ui";
import { useJson } from "../api";
import { cents, EVIDENCE, isNum, num, pct, tone, usd, utc } from "../format";
import type { Cell, PaperHold, Sens, Stat } from "../research";
import type { N } from "../types";

const CALL: Record<string, string> = {
  pass: "border-pos/50 bg-pos/10 text-pos", fail: "border-neg/50 bg-neg/10 text-neg",
  insufficient: "border-[#f59e0b]/50 bg-[#f59e0b]/10 text-[#fbbf24]", none: "border-line bg-panel text-muted",
};

function Tile({ label, value, sub, cls = "" }: { label: string; value: string; sub?: React.ReactNode; cls?: string }) {
  return (
    <div className="panel p-3">
      <div className="label">{label}</div>
      <div className={`num mt-1 text-[20px] ${cls}`}>{value}</div>
      {sub && <div className="mt-0.5 text-[11px] text-muted">{sub}</div>}
    </div>
  );
}

const ci = (s: Stat) => (isNum(s.ci_lo) && isNum(s.ci_hi) ? `${pct(s.ci_lo, 1, true)} to ${pct(s.ci_hi, 1, true)}` : "—");

// One row per bucket: ROI with its 95% interval drawn on a shared scale, so overlapping intervals are visible.
function CellTable({ rows, label }: { rows: (Cell | Sens)[]; label: string }) {
  if (!rows.length) return <Empty>No settled trades.</Empty>;
  const lo = Math.min(-0.1, ...rows.map((r) => r.ci_lo ?? 0)), hi = Math.max(0.1, ...rows.map((r) => r.ci_hi ?? 0));
  const x = (v: number) => `${((Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo)) * 100}%`;
  return (
    <table className="tbl w-full text-[11px]">
      <thead><tr><th className="text-left">{label}</th><th className="text-right">Matches</th><th className="text-right">Trades</th><th className="text-right">P&L</th>
        <th className="text-right">ROI ± SE</th><th className="text-right">t</th><th className="w-[30%]">95% interval</th></tr></thead>
      <tbody>
        {rows.map((r) => {
          const name = "bucket" in r ? r.bucket : r.name;
          return (
            <tr key={name} title={"note" in r ? r.note : undefined}>
              <td className="whitespace-nowrap">{name}{"note" in r && <div className="text-[10px] text-muted">{r.note}</div>}</td>
              <td className="num text-right">{num(r.matches)}</td>
              <td className="num text-right">{num(r.trades)}</td>
              <td className={`num text-right ${tone(r.pnl)}`}>{usd(r.pnl, true)}</td>
              <td className="num text-right">{pct(r.roi, 1, true)} <span className="text-muted">± {pct(r.se)}</span></td>
              <td className="num text-right">{num(r.t, 2)}</td>
              <td>
                {isNum(r.ci_lo) && isNum(r.ci_hi) ? (
                  <div className="relative h-3" title={ci(r)}>
                    <div className="absolute top-0 h-3 w-px bg-muted/60" style={{ left: x(0) }} />
                    <div className="absolute top-[5px] h-[3px] rounded" style={{ left: x(r.ci_lo), width: `calc(${x(r.ci_hi)} - ${x(r.ci_lo)})`, background: (r.ci_lo > 0 ? "#22c55e" : r.ci_hi < 0 ? "#ef4444" : "#7b8698") + "aa" }} />
                    {isNum(r.roi) && <div className="absolute top-[2px] h-2 w-[3px] rounded bg-ink" style={{ left: x(r.roi) }} />}
                  </div>
                ) : <span className="text-muted">—</span>}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function KV({ k, v, note }: { k: string; v: React.ReactNode; note?: string }) {
  return (
    <div className="flex justify-between gap-3 py-0.5" title={note}>
      <span className="text-muted">{k}</span><span className="num text-right">{v}</span>
    </div>
  );
}

export default function PaperHoldPage() {
  const { data: r, error } = useJson<PaperHold>("/api/research/pmus_paper_hold");
  const [bk, setBk] = useState<"price" | "edge" | "game" | "week">("price");
  const [showRule, setShowRule] = useState(false);
  if (!r) return <div className="p-10 text-center text-[13px] text-muted">{error ? `Could not load: ${error}` : "Loading…"}</div>;
  const s = r.settled, c = r.checkpoint, ex = r.execution, color = EVIDENCE[r.evidence].color;
  const half = (x: N) => <span className={tone(x)}>{pct(x, 1, true)}</span>;
  return (
    <div className="space-y-4 p-6">
      <div>
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-[16px] font-semibold">{r.title}</h2><Badge ev={r.evidence} /><span className="text-[11px] text-muted">{r.id} · status {r.status}</span>
        </div>
        <div className={`mt-3 rounded-lg border px-4 py-3 text-[13px] ${CALL[r.evidence_call.level]}`}>
          <div className="font-semibold">
            {r.evidence_call.level === "pass" ? "Passed" : r.evidence_call.level === "fail" ? "Failed" : r.evidence_call.level === "none" ? "No data yet" : "Inconclusive — no positive conclusion supported"}
            {" "}· verdict of record: {r.verdict.state}
          </div>
          <div className="mt-0.5 text-[12px] opacity-90">{r.evidence_call.text}</div>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Tile label="Net P&L (settled)" value={usd(s.pnl, true)} cls={tone(s.pnl)} sub={<>on {usd(s.cost)} cost · rebated fee</>} />
        <Tile label="ROI ± clustered SE" value={`${pct(s.roi, 2, true)}`} sub={<>± {pct(s.se, 2)} · t {num(s.t, 2)}</>} />
        <Tile label="95% interval" value={ci(s)} sub="ROI ± 1.96 SE, by match" />
        <Tile label="Settled sample" value={`${num(s.matches)} matches`} sub={<>{num(s.positions)} positions · {num(s.trades)} trades</>} />
        <Tile label="Effective sample" value={num(s.effective_n)} sub={<>trades ÷ design effect {num(s.design_effect, 2)} (clustering by match)</>} />
        <Tile label="Max drawdown" value={usd(s.max_drawdown)} cls="text-neg" sub={<>settled P&L, peak {usd(s.peak, true)}</>} />
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <Panel className="xl:col-span-2" title={<>Cumulative settled P&L <Badge ev="paper" small /></>}>
          {r.daily.length > 1 ? (
            <Chart height={260} option={{
              grid: { left: 52, right: 16, top: 26, bottom: 24 }, legend: { top: 0, textStyle: { color: "#7b8698", fontSize: 10 } },
              tooltip: { ...TOOLTIP, trigger: "axis", valueFormatter: (v: number) => (v == null ? "—" : `$${v.toFixed(2)}`) },
              xAxis: { type: "category", data: r.daily.map((d) => d.day.slice(5)), ...AXIS },
              yAxis: { type: "value", ...AXIS },
              series: [
                { name: "As recorded (rebated fee)", type: "line", data: r.daily.map((d) => d.cum), showSymbol: false, lineStyle: { color, width: 2 }, itemStyle: { color } },
                { name: "Full fee (no rebate)", type: "line", data: r.daily.map((d) => d.cum_full), showSymbol: false, lineStyle: { color, width: 1, type: "dashed" }, itemStyle: { color } },
                { name: "Drawdown (day's worst)", type: "bar", data: r.daily.map((d) => d.dd), itemStyle: { color: "#ef444466" }, barMaxWidth: 10 },
              ],
            }} />
          ) : <Empty>Not enough days.</Empty>}
          <div className="border-t border-line px-4 py-2 text-[11px] text-muted">
            By settlement day (UTC). Halves by match start (the rule's own check): first {half(s.half_first)}, second {half(s.half_second)}.
            Open now, not in any figure above: {num(r.open.trades)} trades on {num(r.open.matches)} matches, {usd(r.open.cost)} at cost.
          </div>
        </Panel>

        <Panel title="Next checkpoint (frozen schedule)">
          <div className="px-4 py-2 text-[12px]">
            <KV k="Looks at settled matches" v={c.looks.join(" / ")} />
            <KV k="Settled now" v={num(r.verdict.matches)} />
            <KV k="Next look" v={c.next_look ? `${num(c.next_look)} (${num(c.matches_to_go)} to go)` : "final look passed"} />
            <KV k="Pass needs" v={c.next_look ? `ROI > 0, t ≥ ${c.t_needed}, both halves > 0` : "—"} />
            <KV k="Day" v={`${num(c.days, 1)} of ${num(c.max_days)}`} />
            {c.deadline_ts && <KV k="Last look by" v={utc(c.deadline_ts).slice(0, 11)} />}
            <div className="mt-2 border-t border-line pt-2 text-[11px] text-muted">Projection, not a rule:</div>
            <KV k="Settling rate (last 7 days)" v={isNum(c.settled_per_day_7d) ? `${num(c.settled_per_day_7d, 1)} matches/day` : "—"} />
            <KV k="Next look around" v={c.projected_ts ? utc(c.projected_ts).slice(0, 11) : "—"} />
            <KV k="SE at next look, if spread holds" v={pct(c.projected_se_at_next, 2)} />
            <KV k="ROI it would need to pass" v={isNum(c.roi_needed_at_next) ? `≥ ${pct(c.roi_needed_at_next, 1, true)}` : "—"}
              note="t needed × projected SE. The current estimate is far below it." />
          </div>
        </Panel>
      </div>

      <Panel title={<>Breakdowns <span className="text-[11px] font-normal text-muted">descriptive, not tests</span></>}
        right={<Tabs value={bk} onChange={setBk} options={[{ key: "price", label: "Price paid" }, { key: "edge", label: "Edge at signal" }, { key: "game", label: "Game" }, { key: "week", label: "Week (match start)" }]} />}>
        <CellTable rows={r.breakdowns[bk]} label={{ price: "Price paid", edge: "Edge at signal", game: "Game", week: "Week" }[bk]} />
        <div className="border-t border-line px-4 py-2 text-[11px] text-muted">
          {r.breakdowns.cells} cells across these tabs: at a 5% false-positive rate about {num(r.breakdowns.cells * 0.05, 1)} would look "significant" by chance.
          A cell picked after looking would need a fresh, frozen test before it means anything. The frozen rule trades every cell.
          {r.breakdowns.edge_unmatched > 0 && ` ${r.breakdowns.edge_unmatched} trades had no matching signal row and are left out of the edge tab.`}
        </div>
      </Panel>

      <Panel title={<>Is the edge executable? <span className="text-[11px] font-normal text-muted">fills, depth, fees, stricter assumptions</span></>}>
        <div className="grid gap-4 px-4 py-3 text-[12px] lg:grid-cols-3">
          <div>
            <div className="label mb-1">Signal → paper fill</div>
            <KV k="Signals (gap ≥ 4% after fee)" v={num(ex.signals)} />
            <KV k="Still there at the next poll" v={`${num(ex.signals_filled)} (${pct(ex.persistence_rate)})`} note="The paper 'fill': an ask no worse 1-8s later." />
            <KV k="Delay to that poll (median)" v={isNum(ex.fill_delay_s_median) ? `${num(ex.fill_delay_s_median, 2)}s` : "—"} />
            <KV k="Fill price vs signal ask" v={cents(ex.fill_vs_signal_c.mean)} note={`${ex.fill_vs_signal_c.better} better, ${ex.fill_vs_signal_c.same} same; never worse by the rule`} />
            <KV k="Bought by the account" v={num(ex.account_trades)} />
            <KV k="Persisting, not bought" v={num(ex.signals_not_taken)} note="$50 match cap, cash, or 0 shown at the price" />
          </div>
          <div>
            <div className="label mb-1">Depth (assumed, from a cached book)</div>
            <KV k="Size from a book reading" v={pct(ex.size_measured_share)} />
            <KV k="3-contract fallback (no reading)" v={num(ex.size_fallback_trades)} />
            <KV k="Book age of the reading used" v={ex.book_age_s ? `${num(ex.book_age_s.median, 1)}s median, ${num(ex.book_age_s.p90, 1)}s p90` : "—"}
              note="read time minus the book's own transactTime; /book is CDN-cached" />
            <KV k="Readings over 10s old" v={pct(ex.book_age_s?.over_10s_share)} />
            <KV k="Contracts a trade (median)" v={num(ex.contracts_median)} />
            <KV k="Shown at the price (quartiles)" v={ex.size_seen_quartiles ? ex.size_seen_quartiles.map((x) => num(x, 1)).join(" / ") : "—"} />
            <KV k="25-contract cap binding" v={pct(ex.size_cap_binding_share)} />
          </div>
          <div>
            <div className="label mb-1 flex items-center gap-1.5">Observed fills on the same signals <Badge ev="real" small /></div>
            <KV k={`Paper trades with a real order (±${ex.real.window_s}s)`} v={num(ex.real.paper_trades_with_real_order)} />
            <KV k="Real order got a fill" v={`${num(ex.real.real_filled)} (${pct(ex.real.real_fill_rate)})`} />
            <KV k="Real contracts filled ÷ asked" v={pct(ex.real.real_contract_fill_fraction)} />
            <KV k="Real asked / filled (mean)" v={`${num(ex.real.real_qty_mean, 1)} / ${num(ex.real.real_filled_qty_mean, 1)}`} />
            <KV k="Paper contracts, same trades" v={num(ex.real.paper_contracts_mean_same_trades, 1)} />
            <KV k="Real price − paper price" v={cents(ex.real.real_px_minus_paper_c)} />
            <div className="mt-1 text-[11px] text-muted">
              Real orders ask ~{num(ex.real.real_qty_mean, 0)} contracts against the paper's ~{num(ex.real.paper_contracts_mean_same_trades, 0)}: they show
              the price was there, not that the paper size was. Real orders go out ~{num(Math.abs(ex.real.real_dt_s_median ?? 0), 1)}s before the paper's fill poll.
            </div>
          </div>
        </div>
        <div className="border-t border-line">
          <div className="px-4 pt-2 text-[11px] text-muted">Same settled trades under stricter assumptions. No fill is added; costs change, or trades are dropped where the assumption can't be checked.</div>
          <CellTable rows={ex.sensitivity} label="Assumption" />
          <div className="border-t border-line px-4 py-2 text-[11px] text-muted">
            These rows are views of the same trades, not tests, and none can change the verdict. A row that looks better than "As recorded" is a
            description of this sample: "1 contract a trade" above it means the larger paper trades did worse, not that a small fixed size earns that return.
            The rows to plan on are the cost-side ones (full fee, worse prices), because they are where real money would differ.
          </div>
        </div>
      </Panel>

      <div className="grid gap-4 xl:grid-cols-3">
        <Panel title="Fees and rebates">
          <div className="px-4 py-2 text-[12px]">
            <KV k="Fee in the recorded P&L (rebated)" v={usd(ex.fees.rebated_paid)} note="0.0695 × p(1−p) × 30% a contract, the frozen rule" />
            <KV k="Same trades at the full fee" v={usd(ex.fees.full_would_be)} />
            <KV k="P&L as recorded" v={<span className={tone(ex.fees.pnl)}>{usd(ex.fees.pnl, true)}</span>} />
            <KV k="P&L at the full fee" v={<span className={tone(ex.fees.pnl_full)}>{usd(ex.fees.pnl_full, true)}</span>} />
            <div className="mt-2 text-[11px] text-muted">
              The rule assumes the 70% weekly rebate Polymarket US pays through Dec 31 2026. Real rebates arrive weekly for the whole
              account, so none is attributed per paper trade. After Dec 31 the full-fee line is the relevant one.
            </div>
          </div>
        </Panel>
        <Panel title="Out-of-sample and other evidence (never pooled)">
          <div className="space-y-2 px-4 py-2 text-[11px]">
            <div className="text-muted">The rule was fixed on Nov 25 2026 before any of its trades settled, so every settled match here is out of sample for it.</div>
            {r.context.map((x) => (
              <div key={x.id}><div className="flex items-center gap-1.5"><Badge ev={x.evidence} small /><span className="text-ink">{x.title}</span><span className="text-muted">· {x.status.replace(/_/g, " ")}</span></div>
                <div className="text-muted">{x.summary}</div></div>
            ))}
          </div>
        </Panel>
        <Panel title="Multiple testing and limits">
          <div className="space-y-2 px-4 py-2 text-[11px] text-muted">
            <div>
              This account is one pre-registered rule (1 variant), judged only at its fixed looks, so its own t needs no correction. Across the registry,
              {" "}{num(r.multiple_testing.variants_recorded)} variants are on record: a family-wide 5% would need |t| &gt; {num(r.multiple_testing.bonferroni_t, 1)},
              which is the bar for anything picked from the breakdowns above.
            </div>
            <div className="label pt-1">Not available from these logs</div>
            <ul className="list-disc space-y-0.5 pl-4">{r.unavailable.map((u) => <li key={u}>{u}</li>)}</ul>
          </div>
        </Panel>
      </div>

      <Panel title="Frozen rule" right={<button className="text-[11px] text-muted hover:text-ink" onClick={() => setShowRule(!showRule)}>{showRule ? "Hide text" : "Show full text"}</button>}>
        <div className="px-4 py-2 text-[12px]">
          <div className="flex flex-wrap gap-x-6 gap-y-1">
            <KV k="File" v={r.rule.path} />
            <KV k="Fixed" v={r.rule.fixed} />
            <KV k="Fingerprint" v={<>{r.rule.fingerprint} <span className={r.rule.verified ? "text-pos" : r.rule.verified === false ? "text-neg" : "text-muted"}>
              {r.rule.verified ? "✓ matches the file" : r.rule.verified === false ? `✗ file hashes to ${r.rule.fingerprint_now}` : "can't check here"}</span></>} />
          </div>
          <div className="mt-1 text-[11px] text-muted">
            Hypothesis: buying every Polymarket US gap of 4%+ (after fee) under the global price that is still there a second later, and holding to the result, makes money.
          </div>
          {showRule && <pre className="mt-2 whitespace-pre-wrap rounded bg-panel2 p-3 text-[11px] leading-relaxed text-muted">{r.rule.text}</pre>}
        </div>
      </Panel>
    </div>
  );
}
