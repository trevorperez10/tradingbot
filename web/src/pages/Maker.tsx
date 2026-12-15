import { Badge, Bar, Empty, Panel } from "../components/ui";
import { useJson } from "../api";
import { isNum, num, pct, tone, usd, utc } from "../format";
import type { MCell, MDecision, Maker, MakerTest, MStat } from "../research";
import type { N } from "../types";

const VERDICT: Record<string, string> = { PASS: "#22c55e", FAIL: "#ef4444", collecting: "#60a5fa" };
const FP: Record<string, [string, string]> = {
  verified: ["✓ rule file matches", "text-pos"], mismatch: ["✗ rule file changed", "text-neg"], file_missing: ["rule file not on this machine", "text-muted"],
};
const c = (k: number) => `${Math.round(k * 100)}c`;

function RoiT({ s, strong }: { s: MStat | null | undefined; strong?: boolean }) {
  if (!s || !isNum(s.roi)) return <span className="text-muted">—</span>;
  return (
    <span className="num whitespace-nowrap">
      <span className={strong ? tone(s.roi) : ""}>{pct(s.roi, 1, true)}</span>
      <span className="text-muted"> ± {pct(s.se)}</span>
      <span className={`ml-1 text-[10px] ${isNum(s.t) && Math.abs(s.t) >= 2 ? (s.t > 0 ? "text-pos" : "text-neg") : "text-muted"}`}>t {num(s.t, 1)}</span>
    </span>
  );
}

// One check of the pass rule: where the picked K's test half stands today against its bar.
function Check({ name, s, bar, proj, note }: { name: string; s: MStat | null; bar: number; proj: N; note: string }) {
  const t = s?.t ?? null;
  const frac = isNum(t) ? Math.max(0, t) / bar : 0;
  const col = isNum(t) && t >= bar ? "#22c55e" : isNum(t) && t < 0 ? "#ef4444" : "#60a5fa";
  return (
    <tr>
      <td className="whitespace-nowrap">{name}<div className="text-[10px] text-muted">{note}</div></td>
      <td className="text-right"><RoiT s={s} strong /></td>
      <td className="num whitespace-nowrap text-right">{num(t, 2)} <span className="text-muted">/ {num(bar, 1)}</span></td>
      <td className="w-[22%]"><Bar frac={frac} color={col} /></td>
      <td className="num text-right">{isNum(s?.se) ? pct(bar * (s!.se as number), 1, true) : "—"}</td>
      <td className={`num text-right ${isNum(proj) && proj >= bar ? "text-pos" : "text-muted"}`}>{num(proj, 1)}</td>
    </tr>
  );
}

function Decision({ t }: { t: MakerTest }) {
  const v = t.verdict, p: MDecision = t.preview ?? v, b = t.bars;
  const isPreview = !!t.preview;
  if (!isNum(p.k)) {
    return <Empty>No K has {b.min_train}+ train {t.unit} with fills yet, so the rule can't pick one. {v.note ?? ""}</Empty>;
  }
  return (
    <div className="px-4 py-3 text-[12px]">
      <div className="mb-2 text-[11px] text-muted">
        {isPreview ? <>
          <span className="rounded bg-[#f59e0b]/15 px-1.5 py-0.5 text-[#fbbf24]">Preview, not a verdict</span> The frozen procedure run on today's data as if
          the day-{b.looks[0]} look were now. The real look on {t.next_look_ts ? utc(t.next_look_ts) : "—"} uses the data then, and the train / test split moves with it.
        </> : <>The frozen verdict at the latest look (day {num(v.look)}), recomputed on current data.</>}
        {" "}Picked <b className="text-ink">K = {c(p.k as number)}</b> at {b.primary_lat}s: best train 300s-markout t ({num(p.train_mark300_t, 2)}) on the earlier half of {num(p.matches)} {t.unit}; the checks below are on the later half.
      </div>
      <table className="tbl w-full text-[11px]">
        <thead><tr><th className="text-left">Check (test half)</th><th className="text-right">Value ± SE</th><th className="text-right">t / bar</th><th />
          <th className="text-right" title="The ROI that would clear the bar at today's standard error">ROI needed now</th>
          <th className="text-right" title="t if the same effect held to the last look: t × √(21 / days). A projection, not a forecast.">t at day {b.looks[b.looks.length - 1]} if same</th></tr></thead>
        <tbody>
          <Check name="Held to the result" s={p.test_held} bar={b.t_held} proj={t.at_last_look_if_same?.held_t ?? null} note="ROI > 0 and t ≥ 2.5" />
          <Check name="300s markout" s={p.test_mark300} bar={b.t_mark} proj={t.at_last_look_if_same?.mark_t ?? null} note="value 5 min after the fill; > 0 and t ≥ 3" />
          <tr>
            <td>Test P&L a day<div className="text-[10px] text-muted">at 10 contracts a quote</div></td>
            <td className={`num text-right ${tone(p.per_day)}`}>{usd(p.per_day, true)}</td>
            <td className="num whitespace-nowrap text-right"><span className="text-muted">≥ {usd(b.min_per_day)}</span></td>
            <td><Bar frac={isNum(p.per_day) ? p.per_day / b.min_per_day : 0} color={isNum(p.per_day) && p.per_day >= b.min_per_day ? "#22c55e" : "#60a5fa"} /></td>
            <td /><td />
          </tr>
        </tbody>
      </table>
      <div className="mt-2 text-[10px] text-muted">
        All three must hold for a PASS. FAIL if the held ROI's 95% upper bound is below 0 at any look, or no PASS by day {b.looks[b.looks.length - 1]}.
        A PASS only earns a discussion of a small real-money test; nothing here can trade.
      </div>
    </div>
  );
}

function Grid({ cells, unit, primary, picked }: { cells: MCell[]; unit: string; primary: number; picked: N }) {
  if (!cells.some((x) => x.matches)) return <Empty>No settled fills yet.</Empty>;
  return (
    <div className="overflow-x-auto">
      <table className="tbl w-full min-w-[760px] text-[11px]">
        <thead><tr><th className="text-left">K</th><th className="text-left">Latency</th><th className="text-right">{unit}</th><th className="text-right">Fills</th>
          <th className="text-right">Contracts</th><th className="text-right">Held ROI</th><th className="text-right">Markout 10s</th><th className="text-right">60s</th><th className="text-right">300s</th></tr></thead>
        <tbody>
          {cells.map((x) => {
            const prim = Math.abs(x.lat - primary) < 1e-9, pick = prim && isNum(picked) && Math.abs(x.k - picked) < 1e-9;
            return (
              <tr key={`${x.k}-${x.lat}`} className={`${pick ? "bg-[#3b82f6]/10" : ""} ${prim ? "" : "text-muted"}`}>
                <td className="num">{c(x.k)}{pick && <span className="ml-1 text-[9px] text-[#60a5fa]">picked</span>}</td>
                <td className="num">{x.lat}s{prim && <span className="ml-1 text-[9px] text-muted">decides</span>}</td>
                <td className="num text-right">{num(x.matches)}</td>
                <td className="num text-right">{num(x.fills)}</td>
                <td className="num text-right">{num(x.contracts)}</td>
                <td className="text-right"><RoiT s={x.held} strong={prim} /></td>
                <td className="text-right"><RoiT s={x.mark10} /></td>
                <td className="text-right"><RoiT s={x.mark60} /></td>
                <td className="text-right"><RoiT s={x.mark300} strong={prim} /></td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Test({ t }: { t: MakerTest }) {
  const v = t.verdict, b = t.bars, fp = FP[t.fingerprint_state ?? ""];
  const picked = (t.preview ?? v).k;
  const col = VERDICT[v.verdict] ?? "#7b8698";
  return (
    <Panel title={<>
      <Badge ev="simulated_fill" small />
      <span>{t.anchor === "Kalshi mid" ? "Priced off Kalshi" : "Priced off global Polymarket"} · {t.variant}</span>
      <span className="font-mono text-[10px] font-normal text-muted">{t.id}</span>
    </>} right={<span className="rounded px-1.5 py-0.5 text-[11px] font-medium" style={{ color: col, background: col + "1f", border: `1px solid ${col}44` }}>{v.verdict}</span>}>
      <div className="grid gap-3 border-b border-line/60 px-4 py-3 text-[12px] md:grid-cols-4">
        <div><div className="label">Day</div><div className="num mt-0.5 text-[18px]">{num(t.days, 1)} <span className="text-[12px] text-muted">of {b.looks[b.looks.length - 1]}</span></div>
          <div className="text-[10px] text-muted">from the first feed row, {utc(t.start_ts)}</div></div>
        <div><div className="label">Next look</div><div className="num mt-0.5 text-[18px]">{isNum(t.next_look_day) ? `day ${t.next_look_day}` : "—"}</div>
          <div className="text-[10px] text-muted">{t.next_look_ts ? utc(t.next_look_ts) : "after the last look"} · looks {b.looks.join(" / ")}{b.min_first_look ? `, first needs ${b.min_first_look}+ ${t.unit}` : ""}</div></div>
        <div><div className="label">Settled {t.unit} with fills</div><div className="num mt-0.5 text-[18px]">{num(v.matches)}</div>
          <div className="text-[10px] text-muted">at {b.primary_lat}s · {num(t.scored)} scored in all</div></div>
        <div><div className="label">Frozen rule</div><div className="mt-0.5 font-mono text-[14px]">{t.fingerprint ?? "—"}</div>
          {fp && <div className={`text-[10px] ${fp[1]}`}>{fp[0]}</div>}</div>
      </div>
      <Decision t={t} />
      <div className="border-t border-line/60 px-4 pb-1 pt-3 text-[11px] font-medium text-muted">
        Full grid, all settled {t.unit} (descriptive: each cell is one of {t.grid.length} variants; only the {b.primary_lat}s rows decide)
      </div>
      <Grid cells={t.grid} unit={t.unit === "matches" ? "Matches" : "Events"} primary={b.primary_lat} picked={picked} />
      {t.pending && t.pending.length > 0 && (
        <div className="border-t border-line/60 px-4 py-3 text-[11px]">
          <div className="mb-1 font-medium text-muted">Waiting for results (linked matches not yet settled; never in the verdict)</div>
          <div className="flex flex-wrap gap-4">
            {t.pending.map((p) => <span key={p.k} className="num">{c(p.k)}: {num(p.matches)} matches, {num(p.contracts)} contracts, 60s markout <span className={tone(p.mark60_roi)}>{pct(p.mark60_roi, 1, true)}</span></span>)}
          </div>
        </div>
      )}
      {t.groups && t.groups.length > 0 && (
        <div className="border-t border-line/60 px-4 py-3">
          <div className="mb-1 text-[11px] font-medium text-muted">By sport at {b.primary_lat}s, held ROI (informational; many small cells, so some will look good by chance)</div>
          <table className="tbl w-full text-[11px]">
            <thead><tr><th className="text-left">Group</th><th className="text-right">Events</th>{t.k_grid.map((k) => <th key={k} className="text-right">{c(k)}</th>)}</tr></thead>
            <tbody>{t.groups.map((g) => (
              <tr key={g.grp} className={g.control ? "text-muted" : ""}>
                <td>{g.grp}{g.control && <span className="ml-1 text-[10px]">(control, not in the verdict)</span>}</td>
                <td className="num text-right">{num(g.events)}</td>
                {t.k_grid.map((k) => <td key={k} className="text-right"><RoiT s={g.by_k[k.toFixed(2)]} /></td>)}
              </tr>))}</tbody>
          </table>
        </div>
      )}
      {t.control_grid && t.control_grid.some((x) => x.matches) && (
        <details className="border-t border-line/60">
          <summary className="cursor-pointer px-4 py-2 text-[11px] text-muted hover:text-ink">Esports control grid (global leads there; not in the verdict)</summary>
          <Grid cells={t.control_grid} unit="Events" primary={b.primary_lat} picked={null} />
        </details>
      )}
      {t.round_trips && (
        <div className="border-t border-line/60 px-4 py-3">
          <div className="mb-1 text-[11px] font-medium text-muted">Round trips at {b.primary_lat}s (descriptive): a fill on each team pays exactly $1, so paired contracts carry no result risk</div>
          <table className="tbl w-full text-[11px]">
            <thead><tr><th className="text-left">K</th><th className="text-right">Contracts</th><th className="text-right">Paired</th><th className="text-right">Paired P&L</th><th className="text-right">Leftover P&L</th></tr></thead>
            <tbody>{t.round_trips.map((r) => (
              <tr key={r.k}><td className="num">{c(r.k)}</td><td className="num text-right">{num(r.contracts)}</td><td className="num text-right">{pct(r.matched_share, 0)}</td>
                <td className={`num text-right ${tone(r.matched_pnl)}`}>{usd(r.matched_pnl, true)}</td><td className={`num text-right ${tone(r.leftover_pnl)}`}>{usd(r.leftover_pnl, true)}</td></tr>))}</tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

export default function MakerPage() {
  const { data, error } = useJson<Maker>("/api/research/maker");
  if (!data) return <div className="p-10 text-center text-[13px] text-muted">{error ? `Could not load: ${error}` : "Loading…"}</div>;
  return (
    <div className="space-y-4 p-6">
      <div className="panel px-4 py-3 text-[12px] leading-relaxed text-muted">
        <div className="text-ink">Can a resting bid on Polymarket US, a few cents (K) under a leading venue's price and pulled within a fraction of a second of that price moving, make money?</div>
        Simulated fills on the sub-second logs (queue position, post-only, no maker fee), scored hourly by the frozen <span className="font-mono">mm_sim.py</span> / <span className="font-mono">mmk_sim.py</span>.
        Every number here comes from their own code; the page only reads the stored fills. ROI is pooled over dollars with errors clustered by match / event.
        Markout = the anchor's price h seconds after the fill minus the price paid: it shows whether fills are being picked off, which held-to-result P&L is too noisy to show yet.
        No result here is a test of real orders.
      </div>
      {data.tests.length ? data.tests.map((t) => <Test key={`${t.id}-${t.variant}`} t={t} />) : <Empty>No maker logs in the configured databases.</Empty>}
    </div>
  );
}
