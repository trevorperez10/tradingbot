import { useMemo } from "react";
import { useJson } from "../api";
import Chart, { AXIS, TOOLTIP } from "../components/Chart";
import { Badge, Bar, Empty, Panel } from "../components/ui";
import { ago, EVIDENCE, isNum, num, pct, price, tone, usd, utc } from "../format";
import type { Evidence, N, Point } from "../types";

// Shape of /api/hedged (webapi/hedged.py). Everything but `state`, `rule` and `reference` is missing until the bot has run.
interface MatchRow {
  cid: string; title: string; game: string | null; team0: string | null; team1: string | null; n0: number; n1: number; avg0: N; avg1: N;
  pairs: number; pair_cost: N; cost: number; at_risk: number; fills: number; last_ts: number; settled_ts: N; pnl: N;
}
interface Request { ts: number; title: string; team_name: string | null; kind: string; price: N; qty: N; status: string; latency_ms: N }
interface Forward {
  id: string; name: string; asks: string; bar: string; status: string | null; evidence: Evidence; summary: string | null; start: number; last: number; look: number; least: number;
  finished?: number; waiting?: number; counted?: number; per_day?: N; due?: N; at_cutoff?: boolean; expected?: number;
}
interface Hedged {
  generated_ts: number; state: "running" | "halted" | "stale" | "starting" | "not_started" | "unreadable"; error?: string;
  rule: { k: number; quote_size: number; max_net: number; delay_s: number };
  reference: { id: string; title: string; status: string; evidence: Evidence; summary: string }[];
  forward: Forward[];
  updated_ts?: number; started_ts?: number; first_ts?: N; halted?: string | null; feeds?: Record<string, boolean>; links?: N; quotes?: N; live?: N;
  result?: {
    pnl: N; cost: N; roi: N; se: N; t: N; matches: number; fills: number; contracts: number; matches_filled: number; open_matches: number;
    open_cost: number; open_at_risk: number; paired: N; pair_pnl: N; unpaired_pnl: N;
  };
  speed?: {
    requests: number; by_kind: Record<string, number>; busiest_second: number; cap_second: number; exchange_second: number; wait_median: N; wait_p99: N; wait_max: N;
    over_1s: N; refused: N; errors: number; updates: number; feed_median: N; feed_p99_worst: N; live_peak: N;
  };
  daily?: Point[]; hours?: { ts: number; requests: number; busiest: number; wait_p99: N }[]; matches?: MatchRow[]; matches_total?: number; recent?: Request[];
}

const STATE: Record<Hedged["state"], [string, string]> = {
  running: ["Running", "#22c55e"], halted: ["Paused", "#f59e0b"], stale: ["Not updating", "#ef4444"], starting: ["Starting", "#60a5fa"],
  not_started: ["Not started", "#7b8698"], unreadable: ["Can't read its log", "#ef4444"],
};
const day = (ts: number) => new Date(ts * 1000).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
const secs = (x: N | undefined) => (isNum(x) ? `${x < 0.1 ? x.toFixed(3) : x.toFixed(2)}s` : "—");
const KIND: Record<string, string> = { place: "Place", move: "Move", pull: "Cancel" };
const EXPECT: Record<string, string> = { ok: "accepted", refused: "refused: would have crossed", pending: "on its way", error: "failed" };

function Tile({ label, value, sub, cls = "" }: { label: string; value: string; sub: React.ReactNode; cls?: string }) {
  return (
    <div className="panel px-4 py-3">
      <div className="label">{label}</div>
      <div className={`num mt-1 text-[22px] font-semibold leading-tight ${cls}`}>{value}</div>
      <div className="mt-0.5 text-[11px] text-muted">{sub}</div>
    </div>
  );
}

function Row({ name, value, note, frac, bad }: { name: string; value: string; note: string; frac?: number; bad?: boolean }) {
  return (
    <div className="border-t border-line/60 px-4 py-2 first:border-t-0">
      <div className="flex items-baseline justify-between gap-3 text-[12px]"><span>{name}</span><span className={`num ${bad ? "text-neg" : ""}`}>{value}</span></div>
      {isNum(frac) && <div className="mt-1"><Bar frac={frac} color={bad ? "#ef4444" : "#60a5fa"} /></div>}
      <div className="mt-0.5 text-[10px] text-muted">{note}</div>
    </div>
  );
}

function ForwardTest({ t, now }: { t: Forward; now: number }) {
  const open = t.status === "collecting", known = isNum(t.counted), before = now < t.start;
  const [word, col] = !open ? [t.status ?? "Not in the registry", t.status === "pass" ? "#22c55e" : t.status === "fail" ? "#ef4444" : "#7b8698"]
    : before ? [`Starts ${day(t.start)}`, "#60a5fa"] : ["Collecting", "#2dd4bf"];
  return (
    <div className="min-w-0 px-4 py-3 text-[12px]">
      <div className="flex items-baseline justify-between gap-3"><span className="text-[13px] font-semibold">{t.name}</span>
        <span className="whitespace-nowrap text-[11px] font-medium capitalize" style={{ color: col }}>{word}</span></div>
      <div className="mt-1 text-muted">{t.asks}</div>
      {!open ? <div className="mt-3 leading-relaxed">{t.summary}</div> : (
        <>
          <div className="mt-3 flex items-baseline justify-between"><span className="num text-[18px] font-semibold">{known ? `about ${num(t.counted)}` : "—"}<span className="text-[12px] font-normal text-muted"> of {t.look} matches</span></span></div>
          <div className="mt-1.5"><Bar frac={(t.counted ?? 0) / t.look} color="#2dd4bf" /></div>
          <div className="mt-1.5 text-[11px] text-muted">{!known ? "The match list can't be read right now." : before ? `Counts matches from ${day(t.start)}. None has been played yet.` : `Matches from ${day(t.start)}. ${num(t.finished)} finished, ${num(t.waiting)} started without a result yet.`}</div>
          {known && <div className="mt-2">{!t.per_day ? "No finished match in the last week, so no date can be estimated."
            : t.at_cutoff ? <>Result about {day(t.last - 86400)}, the last day counted, with about {num(t.expected)} matches.{t.expected! < t.least && <span className="text-[#f59e0b]"> Under {t.least} means no verdict.</span>}</>
              : <>Result about {day(t.due!)}.</>}</div>}
        </>
      )}
      <div className="mt-2 text-[11px] leading-relaxed text-muted"><span className="text-ink">To pass:</span> {t.bar}</div>
    </div>
  );
}

function PnlChart({ points }: { points: Point[] }) {
  const color = EVIDENCE.shadow.color;
  const option = useMemo(() => ({
    grid: { left: 48, right: 16, top: 12, bottom: 24 },
    tooltip: { ...TOOLTIP, trigger: "axis", valueFormatter: (v: number) => usd(v, true) },
    xAxis: { type: "category", data: points.map((p) => p.day), ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (d: string) => d.slice(5) } },
    yAxis: { type: "value", ...AXIS, axisLabel: { ...AXIS.axisLabel, formatter: (v: number) => `$${v}` } },
    series: [{ name: "Total P&L", type: "line", data: points.map((p) => p.cum_pnl), showSymbol: points.length < 3, lineStyle: { color, width: 2 }, itemStyle: { color } }],
  }), [points, color]);
  return <Chart height={220} option={option} />;
}

function HoursChart({ hours, cap, limit }: { hours: NonNullable<Hedged["hours"]>; cap: number; limit: number }) {
  const option = useMemo(() => ({
    grid: { left: 36, right: 16, top: 12, bottom: 24 },
    tooltip: { ...TOOLTIP, trigger: "axis" },
    xAxis: { type: "category", data: hours.map((h) => utc(h.ts, false).slice(0, 5)), ...AXIS },
    yAxis: { type: "value", ...AXIS, max: limit + 3 },
    series: [{
      name: "Requests in the busiest second", type: "bar", data: hours.map((h) => h.busiest), itemStyle: { color: "#60a5fa" }, barMaxWidth: 18,
      markLine: { silent: true, symbol: "none", label: { color: "#7b8698", fontSize: 10, position: "insideEndTop" },
        data: [{ yAxis: limit, lineStyle: { color: "#ef4444" }, label: { formatter: "exchange limit" } }, { yAxis: cap, lineStyle: { color: "#f59e0b" }, label: { formatter: "our cap" } }] },
    }],
  }), [hours, cap, limit]);
  return <Chart height={170} option={option} />;
}

export default function HedgedPage() {
  const { data: d, error } = useJson<Hedged>("/api/hedged", 20000);
  if (!d) return <div className="p-10 text-center text-[13px] text-muted">{error ? `Could not load: ${error}` : "Loading…"}</div>;
  const [title, col] = STATE[d.state], r = d.result, s = d.speed;
  const down = Object.entries(d.feeds ?? {}).filter(([, up]) => !up).map(([k]) => k);
  const quiet = d.state === "running" && !d.live;
  return (
    <div className="space-y-4 p-6">
      <div className="panel flex flex-wrap items-center gap-x-5 gap-y-1 px-4 py-3 text-[12px]">
        <span className="flex items-center gap-2 text-[14px] font-semibold" style={{ color: col }}><span className="h-2 w-2 rounded-full" style={{ background: col }} />{title}</span>
        <Badge ev="shadow" small />
        <span className="text-ink">No orders are sent and no money is used.</span>
        {isNum(d.updated_ts) && <span className="text-muted">Last update {ago(d.generated_ts - d.updated_ts)}</span>}
        {d.state === "running" && <span className="text-muted">{quiet ? `No match is in play. ${num(d.links)} matches on the list` : `${num(d.live)} matches in play, ${num(d.quotes)} quotes resting`}</span>}
        {isNum(d.first_ts) && <span className="text-muted">Collecting since {utc(d.first_ts)}</span>}
        {d.halted && <span className="text-[#f59e0b]">Reason: {d.halted}</span>}
        {!!d.live && down.length > 0 && <span className="text-neg">Price feed down: {down.join(", ")}</span>}
        {error && <span className="text-neg">Refresh failed: {error}</span>}
      </div>

      <div className="panel px-4 py-3 text-[12px] leading-relaxed text-muted">
        While a match is in play, the bot pretends to rest a bid of {d.rule.quote_size} contracts on each team, {Math.round(d.rule.k * 100)}¢ under global Polymarket's price, holding at most {d.rule.max_net} more of one team than the other.
        Every request is delayed {d.rule.delay_s.toFixed(2)}s before it counts, and a fill needs a real trade that reaches our simulated place in line.
        <span className="text-ink"> The main question here is whether we keep up with live prices.</span> Profit is judged by the three tests below.
      </div>

      <Panel title={<>Tests on new matches <Badge ev="simulated_fill" small /></>} right={<span className="text-[11px] text-muted">{isNum(d.forward[0]?.per_day) && `${num(d.forward[0].per_day, 0)} counted matches a day over the last week`}</span>}>
        <div className="grid divide-y divide-line/60 xl:grid-cols-3 xl:divide-x xl:divide-y-0">{d.forward.map((t) => <ForwardTest key={t.id} t={t} now={d.generated_ts} />)}</div>
        <div className="border-t border-line/60 px-4 py-2.5 text-[11px] leading-relaxed text-muted">
          Each rule was fixed before its first match and gets one look, so no returns are shown until then. The three share most of their matches, so they aren't independent.
          Counts are estimates: a match counts only if the strategy had a fill, which was {pct(713 / 880, 0)} of finished matches in December. t is the result divided by its margin of error; around 2 is suggestive, 3 is solid.
        </div>
      </Panel>

      {!r || !s ? <div className="panel"><Empty>{d.error ?? "Nothing recorded yet."}</Empty></div> : (
        <>
          <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
            <Tile label="Simulated P&L (finished matches)" value={r.matches ? usd(r.pnl, true) : "—"} cls={tone(r.pnl)}
              sub={r.matches ? <>{pct(r.roi, 1, true)}{isNum(r.se) && <> ± {pct(r.se)}</>} on {usd(r.cost)} · {r.matches} matches</> : "no match with a fill has finished"} />
            <Tile label="Simulated fills" value={num(r.fills)} sub={<>{num(r.contracts)} contracts on {num(r.matches_filled)} matches</>} />
            <Tile label="Contracts paired" value={pct(r.paired, 0)} sub="one of each team: pays $1 whoever wins" />
            <Tile label="At risk now" value={usd(r.open_at_risk)} sub={<>{num(r.open_matches)} unfinished {r.open_matches === 1 ? "match" : "matches"}, {usd(r.open_cost)} spent</>} />
          </div>

          <div className="grid gap-4 xl:grid-cols-3">
            <Panel title="Are we keeping up?" right={<span className="text-[11px] text-muted">last 24 hours</span>}>
              {!s.requests ? <Empty>No requests yet: it only quotes while a match is in play.</Empty> : (
                <>
                  <Row name="Busiest second" value={`${s.busiest_second} of ${s.exchange_second}`} frac={s.busiest_second / s.exchange_second} bad={s.busiest_second > s.cap_second}
                    note={`Requests. Our cap is ${s.cap_second}; the exchange allows ${s.exchange_second} for all our programs together.`} />
                  <Row name="Wait before a request" value={`${secs(s.wait_median)} typical`} bad={isNum(s.wait_p99) && s.wait_p99 > 1}
                    note={`Slowest 1% over ${secs(s.wait_p99)}, longest ${secs(s.wait_max)}. Over 1 second: ${pct(s.over_1s, 2)}.`} />
                  <Row name="Global's price arrives" value={`${secs(s.feed_median)} late`} note={`In the worst minute, the slowest 1% were over ${secs(s.feed_p99_worst)} late. ${num(s.updates)} updates.`} />
                  <Row name="Refused on arrival" value={pct(s.refused, 1)} note="The price had moved by the time the request would have landed." />
                  <Row name="Requests" value={num(s.requests)} note={`${Object.entries(s.by_kind).map(([k, n]) => `${num(n)} ${(KIND[k] ?? k).toLowerCase()}`).join(", ")}${s.errors ? ` · ${s.errors} failed` : ""}`} bad={s.errors > 0} />
                </>
              )}
            </Panel>
            <div className="space-y-4 xl:col-span-2">
              <Panel title="Simulated P&L, finished matches" right={isNum(r.pair_pnl) && <span className="num text-[11px] text-muted">pairs {usd(r.pair_pnl, true)} · unpaired {usd(r.unpaired_pnl, true)}</span>}>
                {d.daily?.length ? <PnlChart points={d.daily} /> : <Empty>The chart starts when the first match with a fill finishes.</Empty>}
              </Panel>
              <Panel title="Busiest second, by hour (UTC)">
                {d.hours?.length ? <HoursChart hours={d.hours} cap={s.cap_second} limit={s.exchange_second} /> : <Empty>No requests in the last 24 hours.</Empty>}
              </Panel>
            </div>
          </div>

          <Panel title="Matches with a simulated fill" right={isNum(d.matches_total) && d.matches_total > (d.matches?.length ?? 0) && <span className="text-[11px] text-muted">latest {d.matches?.length} of {d.matches_total}</span>}>
            {!d.matches?.length ? <Empty>No fills yet.</Empty> : (
              <div className="overflow-x-auto"><table className="tbl w-full text-[12px]">
                <thead><tr><th className="text-left">Match</th><th className="text-left">Last fill</th><th className="text-right">First team</th><th className="text-right">Second team</th><th className="text-right">Paired</th>
                  <th className="text-right">Cost of a pair</th><th className="text-right">Spent</th><th className="text-right">At risk</th><th className="text-right">P&L</th></tr></thead>
                <tbody>{d.matches.map((m) => (
                  <tr key={m.cid}>
                    <td className="max-w-[280px] truncate" title={m.title}>{m.title} <span className="text-[10px] text-muted">{m.game}</span></td>
                    <td className="num whitespace-nowrap text-muted">{utc(m.last_ts)}</td>
                    <td className="num whitespace-nowrap text-right" title={m.team0 ?? undefined}>{num(m.n0, 1)} <span className="text-muted">at {price(m.avg0)}</span></td>
                    <td className="num whitespace-nowrap text-right" title={m.team1 ?? undefined}>{num(m.n1, 1)} <span className="text-muted">at {price(m.avg1)}</span></td>
                    <td className="num text-right">{num(m.pairs, 1)}</td>
                    <td className="num text-right">{usd(m.pair_cost)}</td>
                    <td className="num text-right">{usd(m.cost)}</td>
                    <td className="num text-right">{isNum(m.settled_ts) ? "—" : usd(m.at_risk)}</td>
                    <td className={`num text-right ${tone(m.pnl)}`}>{isNum(m.settled_ts) ? usd(m.pnl, true) : <span className="text-muted">not finished</span>}</td>
                  </tr>))}</tbody>
              </table></div>
            )}
          </Panel>

          <details className="panel">
            <summary className="cursor-pointer px-4 py-3 text-[13px] font-semibold">Latest requests it would have sent</summary>
            {!d.recent?.length ? <Empty>None in the last 24 hours.</Empty> : (
              <div className="overflow-x-auto"><table className="tbl w-full text-[12px]">
                <thead><tr><th className="text-left">Time</th><th className="text-left">Match</th><th className="text-left">Team</th><th className="text-left">Request</th><th className="text-right">Price</th><th className="text-right">Contracts</th><th className="text-right">Wait</th><th className="text-left">Outcome</th></tr></thead>
                <tbody>{d.recent.map((x, i) => (
                  <tr key={i}><td className="num whitespace-nowrap text-muted">{utc(x.ts)}</td><td className="max-w-[260px] truncate">{x.title}</td><td>{x.team_name ?? "—"}</td><td>{KIND[x.kind] ?? x.kind}</td>
                    <td className="num text-right">{isNum(x.price) ? x.price.toFixed(2) : "—"}</td><td className="num text-right">{num(x.qty)}</td><td className="num text-right">{isNum(x.latency_ms) ? secs(x.latency_ms / 1000) : "—"}</td>
                    <td className="text-muted">{EXPECT[x.status] ?? x.status}</td></tr>))}</tbody>
              </table></div>
            )}
          </details>
        </>
      )}

      <Panel title="What earlier tests said" right={<span className="text-[11px] text-muted">simulated on recorded matches; not added to anything above</span>}>
        <div className="divide-y divide-line/60 text-[12px]">
          {d.reference.map((e) => (
            <div key={e.id} className="px-4 py-2.5"><div className="flex flex-wrap items-center gap-2"><Badge ev={e.evidence} small /><span>{e.title}</span><span className="text-[11px] text-muted">{e.status}</span></div>
              <div className="mt-1 text-[11px] leading-relaxed text-muted">{e.summary}</div></div>))}
        </div>
      </Panel>
    </div>
  );
}
