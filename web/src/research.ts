// Shapes of /api/research/* (webapi/research.py). Any number may be null: shown as "—", never 0.
import type { Evidence, N } from "./types";

export interface Stat {
  matches: number; trades: number; cost: number; pnl: number; roi: N; se: N; t: N; ci_lo: N; ci_hi: N;
  se_iid?: N; design_effect?: N; effective_n?: N;
}
export interface Cell extends Stat { bucket: string }
export interface Sens extends Stat { name: string; note: string }
export interface PaperHold {
  id: string; title: string; evidence: Evidence; status: string; registry_summary: string;
  rule: { text: string; path: string; fingerprint: string; since: string; fingerprint_now: string | null; verified: boolean | null; fixed: string;
          constants: Record<string, number | number[]> };
  start_ts: N; verdict: { state: string; look: N; matches: number };
  checkpoint: { looks: number[]; next_look: N; matches_to_go: N; days: number; max_days: number; deadline_ts: N; settled_per_day_7d: N;
                projected_ts: N; t_needed: number; projected_se_at_next: N; roi_needed_at_next: N };
  evidence_call: { level: "pass" | "fail" | "insufficient" | "none"; text: string };
  settled: Stat & { positions: number; half_first: N; half_second: N; max_drawdown: number; peak: number };
  open: { trades: number; matches: number; cost: number };
  daily: { day: string; pnl: number; cost: number; matches: number; cum: number; dd: number; cum_full: N }[];
  breakdowns: { price: Cell[]; edge: Cell[]; game: Cell[]; week: Cell[]; edge_unmatched: number; cells: number };
  execution: {
    signals: number; signals_filled: number; persistence_rate: N; fill_delay_s_median: N;
    fill_vs_signal_c: { mean: N; better: N; same: N }; account_trades: number; signals_not_taken: N;
    size_measured_share: N; size_fallback_trades: number; size_cap_binding_share: N; contracts_median: N; size_seen_quartiles: number[] | null;
    size_reading_gap_s_median: N; book_age_s: { median: number; p90: number; over_10s_share: number } | null;
    fees: { rebated_paid: number; full_would_be: number; pnl: number; pnl_full: number };
    real: { paper_trades_with_real_order: number; real_filled: number; real_fill_rate: N; real_contract_fill_fraction: N; real_qty_mean: N;
            real_filled_qty_mean: N; paper_contracts_mean_same_trades: N; real_px_minus_paper_c: N; real_dt_s_median: N; window_s: number };
    sensitivity: Sens[];
  };
  context: { id: string; title: string; evidence: Evidence; status: string; summary: string }[];
  multiple_testing: { variants_recorded: number; experiments: number; bonferroni_t: number; this_experiment_variants: N };
  unavailable: string[];
}
export interface ExpRow {
  id: string; title: string; evidence: Evidence; status: string; why: string | null; summary: string; markets: string[]; fixed: string | null;
  verdict_date: string | null; variants: N; live: string | null; fingerprint: string | null; fingerprint_since: string | null;
  fingerprint_state: "verified" | "mismatch" | "file_missing" | "unreadable" | null; changes: number; notes: string | null;
  live_sample: { matches: number; positions: number; pnl: number; roi: N; roi_se: N; open_matches: number } | null;
}
export interface Experiments {
  rows: ExpRow[]; evidence_levels: Evidence[];
  multiple_testing: { variants_recorded: number; experiments_with_count: number; experiments: number; expected_false_positives_5pct: number; bonferroni_t: number };
}

// /api/research/maker
export interface MStat { matches: number; trades: number; cost: number; pnl: number; roi: N; se: N; t: N }
export interface MCell { k: number; lat: number; matches: number; fills: number; contracts: number; held: MStat; mark10: MStat | null; mark60: MStat | null; mark300: MStat | null }
export interface MDecision {
  verdict: string; look: N; matches: number; days: number; k: N; train_mark300_t: N; per_day: N; note: string | null;
  test_held: MStat | null; test_mark300: MStat | null;
}
export interface MakerTest {
  id: string; variant: "one-sided" | "two-sided"; anchor: string; unit: "matches" | "events"; title: string; status: string | null; summary: string | null;
  fingerprint: string | null; fingerprint_state: string | null; start_ts: number; scored: number; k_grid: number[]; lat_grid: number[];
  grid: MCell[]; verdict: MDecision; preview: MDecision | null; at_last_look_if_same: { held_t: N; mark_t: N } | null;
  days: number; next_look_day: N; next_look_ts: N;
  bars: { t_held: number; t_mark: number; min_per_day: number; looks: number[]; min_first_look: number; min_train: number; primary_lat: number };
  pending?: { k: number; matches: number; fills: number; contracts: number; cost: number; mark60_roi: N; ts: number }[];
  control_grid?: MCell[];
  groups?: { grp: string; events: number; control: boolean; by_k: Record<string, MStat> }[];
  round_trips?: { k: number; contracts: number; matched_share: N; matched_pnl: number; leftover_pnl: number }[];
}
export interface Maker { generated_ts: number; tests: MakerTest[] }
