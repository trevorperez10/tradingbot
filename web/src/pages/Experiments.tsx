import { useState } from "react";
import { Badge, Panel } from "../components/ui";
import { useJson } from "../api";
import { EVIDENCE, num, pct, tone, usd } from "../format";
import type { Experiments, ExpRow } from "../research";
import type { Evidence } from "../types";

const STATUS: Record<string, string> = {
  pass: "#22c55e", fail: "#ef4444", not_supported: "#ef4444", collecting: "#60a5fa", lead: "#fbbf24",
  pass_not_replicated: "#fbbf24", retracted: "#7b8698", void: "#7b8698", stopped: "#7b8698", descriptive: "#7b8698", unrecorded: "#ef4444",
};
const ORDER: Evidence[] = ["real", "shadow", "paper", "price_log", "simulated_fill", "historical_backtest", "descriptive"];
const FP: Record<string, [string, string]> = {
  verified: ["✓ matches", "text-pos"], mismatch: ["✗ changed", "text-neg"], file_missing: ["not on this machine", "text-muted"], unreadable: ["unreadable", "text-muted"],
};
// Experiments with a detail page.
const DETAIL: Record<string, string> = { pmus_paper_hold: "#/research/pmus_paper_hold", pmus_maker_subsecond: "#/research/maker", pmus_maker_kalshi_anchor: "#/research/maker" };
// Same column widths in every evidence panel, so the tables line up down the page.
const COLS = ["26%", "15%", "13%", "32%", "10%", "4%"];
const TH = "px-3 py-2 text-left text-[10px] font-medium uppercase tracking-wide text-muted";
const TD = "px-3 py-2.5 align-top";

function StatusPill({ s }: { s: string }) {
  const c = STATUS[s] ?? "#7b8698";
  return (
    <span className="inline-block whitespace-nowrap rounded px-1.5 py-0.5 text-[10px] font-medium"
      style={{ color: c, background: c + "1f", border: `1px solid ${c}44` }}>{s.replace(/_/g, " ")}</span>
  );
}

function Row({ e }: { e: ExpRow }) {
  const s = e.live_sample;
  const fp = FP[e.fingerprint_state ?? "unreadable"];
  return (
    <tr className="border-t border-line/70 hover:bg-panel2/40">
      <td className={TD}>
        <div className="text-[12px] leading-snug text-ink">
          {DETAIL[e.id] ? <a className="text-[#60a5fa] hover:underline" href={DETAIL[e.id]}>{e.title} →</a> : e.title}
        </div>
        <div className="mt-0.5 text-[10px] text-muted">
          <span className="font-mono">{e.id}</span>
          {e.markets.length > 0 && <> · {e.markets.join(", ")}</>}
          {e.live && <span className="ml-1 rounded bg-pos/15 px-1 text-pos">runs now · {e.live}</span>}
        </div>
      </td>
      <td className={TD}>
        <StatusPill s={e.status} />
        <div className="mt-1 text-[10px] leading-snug text-muted">{e.why}</div>
        {e.verdict_date && <div className="text-[10px] text-muted">verdict {e.verdict_date}</div>}
      </td>
      <td className={`${TD} text-right`}>
        {s ? (
          <>
            <div className={`num text-[13px] ${tone(s.pnl)}`}>{usd(s.pnl, true)}</div>
            <div className="num text-[10px] text-muted">{pct(s.roi, 1, true)} ± {pct(s.roi_se)}</div>
            <div className="num text-[10px] text-muted">{num(s.matches)} matches · {num(s.open_matches)} open</div>
          </>
        ) : <span className="text-[10px] text-muted">not read live</span>}
      </td>
      <td className={`${TD} text-[11px] leading-relaxed text-muted`}>
        {e.summary}
        {e.notes && <div className="mt-1 text-[10px] opacity-80">{e.notes}</div>}
      </td>
      <td className={TD}>
        {e.fingerprint ? (
          <>
            <div className="font-mono text-[11px] text-ink">{e.fingerprint}</div>
            <div className={`text-[10px] ${fp[1]}`}>{fp[0]}</div>
            <div className="text-[10px] text-muted">since {e.fingerprint_since}{e.changes ? ` · ${e.changes} change${e.changes > 1 ? "s" : ""}` : ""}</div>
          </>
        ) : <span className="text-[10px] text-muted/70">—</span>}
      </td>
      <td className={`${TD} num text-right text-[11px]`}>{e.variants ?? <span className="text-muted/70">—</span>}</td>
    </tr>
  );
}

export default function ExperimentsPage() {
  const { data, error } = useJson<Experiments>("/api/research/experiments");
  const [filter, setFilter] = useState<string>("all");
  if (!data) return <div className="p-10 text-center text-[13px] text-muted">{error ? `Could not load: ${error}` : "Loading…"}</div>;
  const m = data.multiple_testing;
  const statuses = ["all", ...Array.from(new Set(data.rows.map((r) => r.status)))];
  return (
    <div className="space-y-4 p-6">
      <div className="panel grid gap-4 px-4 py-3 text-[12px] md:grid-cols-4">
        <div><div className="label">Experiments</div><div className="num mt-0.5 text-[18px] text-ink">{num(m.experiments)}</div></div>
        <div><div className="label">Variants on record</div><div className="num mt-0.5 text-[18px] text-ink">{num(m.variants_recorded)}</div>
          <div className="text-[10px] text-muted">on {num(m.experiments_with_count)} experiments; the rest have no count</div></div>
        <div><div className="label">"Significant" by chance</div><div className="num mt-0.5 text-[18px] text-ink">~{num(m.expected_false_positives_5pct)}</div>
          <div className="text-[10px] text-muted">at 5% per variant</div></div>
        <div><div className="label">Family-wide 5% needs</div><div className="num mt-0.5 text-[18px] text-ink">|t| &gt; {num(m.bonferroni_t, 1)}</div>
          <div className="text-[10px] text-muted">Bonferroni over every variant</div></div>
        <div className="text-[11px] text-muted md:col-span-4">
          A positive estimate or one high t is not proof of an edge; the bar is a frozen rule passing on fresh data. Evidence levels are shown apart and never pooled.
          "Live data" is computed from the databases for the five books the dashboard reads; for the rest the result is in the registry's text.
        </div>
      </div>
      <div className="flex flex-wrap gap-1.5 text-[11px]">
        {statuses.map((s) => (
          <button key={s} onClick={() => setFilter(s)}
            className={`rounded-md border px-2 py-1 ${filter === s ? "border-[#3b82f6]/60 bg-panel2 text-ink" : "border-line text-muted hover:text-ink"}`}>
            {s !== "all" && <span className="mr-1 inline-block h-1.5 w-1.5 rounded-full align-middle" style={{ background: STATUS[s] ?? "#7b8698" }} />}
            {s.replace(/_/g, " ")} {s !== "all" && <span className="num ml-0.5 text-muted">{data.rows.filter((r) => r.status === s).length}</span>}
          </button>
        ))}
      </div>
      {ORDER.map((ev) => {
        const rows = data.rows.filter((r) => r.evidence === ev && (filter === "all" || r.status === filter));
        if (!rows.length) return null;
        return (
          <Panel key={ev} title={<><Badge ev={ev} /> <span className="text-[11px] font-normal text-muted">{rows.length} experiment{rows.length > 1 ? "s" : ""}</span></>}>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[980px] table-fixed border-collapse">
                <colgroup>{COLS.map((w, i) => <col key={i} style={{ width: w }} />)}</colgroup>
                <thead><tr>
                  <th className={TH}>Experiment</th><th className={TH}>Status</th><th className={`${TH} text-right`}>Live data</th>
                  <th className={TH}>Reported result · next checkpoint</th><th className={TH}>Frozen rule</th><th className={`${TH} text-right`}>Var.</th>
                </tr></thead>
                <tbody>{rows.map((e) => <Row key={e.id} e={e} />)}</tbody>
              </table>
            </div>
          </Panel>
        );
      })}
      <div className="text-[11px] text-muted">Colours: {ORDER.map((e) => <span key={e} className="mr-2" style={{ color: EVIDENCE[e].color }}>{EVIDENCE[e].label}</span>)}</div>
    </div>
  );
}
