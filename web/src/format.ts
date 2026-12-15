import type { Evidence, N } from "./types";

// One colour per evidence level, used everywhere a number or line appears. P&L sign uses green / red separately.
export const EVIDENCE: Record<Evidence, { label: string; color: string; dashed?: boolean }> = {
  real: { label: "Real money", color: "#3b82f6" },
  shadow: { label: "Shadow", color: "#f59e0b" },
  paper: { label: "Paper", color: "#a78bfa" },
  simulated_fill: { label: "Simulated fills", color: "#2dd4bf" },
  price_log: { label: "Price log", color: "#64748b" },
  historical_backtest: { label: "Backtest", color: "#94a3b8", dashed: true },
  descriptive: { label: "Descriptive", color: "#6b7280" },
};

const ok = (x: N | undefined): x is number => x !== null && x !== undefined && Number.isFinite(x);
export const dash = "—";
export const usd = (x: N | undefined, sign = false) =>
  ok(x) ? `${sign && x > 0 ? "+" : x < 0 ? "−" : ""}$${Math.abs(x).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : dash;
export const pct = (x: N | undefined, d = 1, sign = false) => (ok(x) ? `${sign && x > 0 ? "+" : x < 0 ? "−" : ""}${Math.abs(x * 100).toFixed(d)}%` : dash);
export const num = (x: N | undefined, d = 0) => (ok(x) ? x.toLocaleString("en-US", { maximumFractionDigits: d, minimumFractionDigits: d }) : dash);
export const cents = (x: N | undefined, d = 2) => (ok(x) ? `${x > 0 ? "+" : x < 0 ? "−" : ""}${Math.abs(x).toFixed(d)}¢` : dash);
export const price = (x: N | undefined) => (ok(x) ? x.toFixed(3) : dash);
export const tone = (x: N | undefined) => (!ok(x) || x === 0 ? "text-ink" : x > 0 ? "text-pos" : "text-neg");
export const isNum = ok;

export function ago(s: number) {
  if (s < 90) return `${Math.round(s)}s ago`;
  if (s < 5400) return `${Math.round(s / 60)}m ago`;
  if (s < 172800) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}
export const utc = (ts: number, withDate = true) =>
  new Date(ts * 1000).toISOString().replace("T", " ").slice(withDate ? 5 : 11, 19) + " UTC";
