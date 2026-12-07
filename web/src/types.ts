// Shapes of /api/overview (webapi/data.py). Any number may be null: no data is shown as "—", never as 0.
export type Evidence = "real" | "shadow" | "paper" | "simulated_fill" | "price_log" | "historical_backtest";
export type N = number | null;

export interface Book {
  key: string; label: string; evidence: Evidence; registry: string;
  pnl: number; cost: number; roi: N; roi_se: N; matches: number; trades: number; wins: number; losses: number; voids: number;
  win_rate: N; expected_win_rate: N; avg_edge: N; avg_slippage_c: N; entered: number; open_matches: number; open_cost: number;
  prior_pnl: N; spark: number[];
}
export interface Point { day: string; pnl: number; cost: number; matches: number; won: number; lost: number; cum_pnl: number; cum_cost: number; cum_matches: number; cum_roi: N; cum_win_rate: N }
export interface Series { key: string; label: string; evidence: Evidence; points: Point[] }
export interface Backtest { id: string; title: string; status: string; summary: string; date: string | null }
export interface Strategy {
  id: string; title: string; evidence: Evidence; status: string; running: boolean; summary: string; book: string | null;
  pnl?: number; roi?: N; roi_se?: N; matches?: number; trades?: number; win_rate?: N; progress?: string;
}
export interface Exec {
  label: string; evidence: Evidence; orders: number; filled: number; fill_rate: N; fill_fraction: N; latency_ms_median: N; latency_ms_p90: N;
  avg_slippage_c: N; errors: number; held_back: Record<string, number>; daily: { day: string; fill_rate: number; fill_frac: number; orders: number }[];
}
export interface Prematch extends Book {
  verdict: { state: string; matches: number; next_look: N; looks: number[]; days: number; max_days: number; look: N } | null;
  edges?: { lo: number; hi: number; signals: number; filled: number }[];
  filters: { min_edge: number; min_side_fair: number; max_global_spread: number; max_us_spread: number; cooldown_s: number; max_fills_per_side: number; fill_window_s: [number, number]; match_cap_usd: number };
}
export interface Market {
  cid: string; title: string; team0: string; team1: string; game: string; age_s: number; global_bid: N; global_ask: N; global_mid: N;
  us_bid: N; us_ask: N; us_spread_c: N; best_edge: N; best_side: string | null;
}
export interface Activity { ts: number; kind: string; mode: string | null; level: "info" | "warn" | "error"; source: string; title: string | null; message: string }
export interface Risk {
  evidence: Evidence; stage_start: number; daily_pnl: number; daily_limit: number; daily_room: number; stage_pnl: number; total_limit: number; total_room: number;
  open_cost: number; open_limit: number; orders_today: number; orders_limit: number; order_usd: number; match_usd: number; sizing: string; first_frac: number;
  drawdown: number; peak: number; stop_file: boolean; rebate_until: number; last_order_ts: N;
}
export interface Health { feeds: { name: string; age_s: number; ok: boolean; detail: string; errors: number }[]; services: Record<string, string> | null }
export interface Overview {
  generated_ts: number; range: { key: string; start: number; end: number; label: string };
  kpis: Record<string, Book>;
  real_earlier_stages: { label: string; first_ts: number; until_ts: number; pnl: number; cost: number; matches: number; open_cost: number } | null; active: { running: number; by_evidence: Record<string, number> };
  performance: Series[]; backtests: Backtest[]; strategies: Strategy[]; execution: Record<string, Exec>;
  prematch: Prematch | null; markets: Market[]; activity: Activity[]; risk: Risk | null; health: Health;
}
export type RangeKey = "today" | "7d" | "30d" | "90d" | "all";
