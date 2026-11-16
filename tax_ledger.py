"""Tax records for the real-money stage, built from Kalshi's own fills and settlements (read-only).

    python tax_ledger.py [--dir /var/lib/tradingbot/tax] [--year 2026]

Needs the production key (KALSHI_LIVE_API_KEY + KALSHI_LIVE_PRIVATE_KEY_PATH) for signed GETs only: this module
never places an order. Each run:
  1. Fetches every fill (`/portfolio/fills`) and settlement (`/portfolio/settlements`) and merges them into an archive
     in `--dir` (fills.json keyed by fill_id, settlements.json keyed by ticker + settled_time). Kalshi moves old
     records to separate /historical endpoints after a cutoff, so the archive is what keeps the full year.
  2. Writes, per tax year (by the date a position closed):
     ledger-YEAR.csv   one row per market position, marked bot / manual (the bot's from live_orders order ids): opened, closed, contracts, cost basis (prices + buy fees),
                       proceeds (settlement payout + any sales less their fees), fees, gain/loss, result
     summary-YEAR.csv  totals by month and for the year
     open-positions.csv positions without a settlement yet (no gain or loss realised)
  3. Checks each settlement's own cost and fee figures against the fills and lists any mismatch.

How the gain is figured is not tax advice: event-contract tax treatment is unsettled, and a tax professional decides
how to report it. The ledger gives them complete, exchange-sourced numbers. Kalshi's own monthly P&L statements and
transaction CSV (Account -> Tax Info / Documents) are the reference to reconcile against.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

log = logging.getLogger(__name__)


def _d(x: Any) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _ts(fill: dict) -> datetime:
    if fill.get("created_time"):
        return datetime.fromisoformat(str(fill["created_time"]).replace("Z", "+00:00"))
    return datetime.fromtimestamp(int(fill["ts"]), timezone.utc)


def merge_archive(path: Path, rows: Iterable[dict], key) -> list[dict]:
    """Merge `rows` into the JSON archive at `path` by `key(row)`; newer copies of a record replace older ones."""
    old = json.loads(path.read_text()) if path.exists() else []
    merged = {key(r): r for r in old}
    merged.update({key(r): r for r in rows})
    out = sorted(merged.values(), key=lambda r: str(r.get("created_time") or r.get("settled_time") or ""))
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, indent=1))
    tmp.replace(path)
    return out


def fill_key(f: dict) -> str:
    return str(f.get("fill_id") or f.get("trade_id"))


def settlement_key(s: dict) -> str:
    return f"{s['ticker']}|{s.get('settled_time')}"


def positions(fills: list[dict], settlements: list[dict], bot_orders: set[str] = frozenset()
              ) -> tuple[list[dict], list[dict], list[str]]:
    """One record per market: buys add contracts and cost (price + fee), sells add proceeds (price - fee), the
    settlement adds its payout (`revenue`, cents). Returns (closed, open, mismatch notes)."""
    by_market: dict[str, dict] = defaultdict(lambda: {"buys": 0.0, "sells": 0.0, "cost": 0.0, "sale_proceeds": 0.0,
                                                      "fees": 0.0, "opened": None, "fills": 0, "sides": set(),
                                                      "bot": 0})
    for f in fills:
        p = by_market[f["ticker"]]
        side = f.get("outcome_side") or f.get("side") or "yes"
        price = _d(f.get("yes_price_dollars") if side == "yes" else f.get("no_price_dollars"))
        n, fee = _d(f.get("count_fp")), _d(f.get("fee_cost"))
        when = _ts(f)
        p["fills"] += 1
        p["bot"] += f.get("order_id") in bot_orders
        p["sides"].add(side)
        p["fees"] += fee
        if (f.get("action") or "buy") == "sell":
            p["sells"] += n
            p["sale_proceeds"] += n * price - fee
        else:
            p["buys"] += n
            p["cost"] += n * price + fee
            p["opened"] = min(p["opened"], when) if p["opened"] else when
    settled = {}
    for s in settlements:
        settled[s["ticker"]] = s
    closed, still_open, notes = [], [], []
    for ticker, p in sorted(by_market.items(), key=lambda kv: kv[1]["opened"] or datetime.max.replace(tzinfo=timezone.utc)):
        row = {"ticker": ticker, "event_ticker": ticker.rsplit("-", 1)[0],
               "side": "/".join(sorted(p["sides"])), "opened_utc": p["opened"].isoformat() if p["opened"] else "",
               "contracts": round(p["buys"], 2), "contracts_sold": round(p["sells"], 2),
               "cost_basis": round(p["cost"], 4), "fees": round(p["fees"], 4), "fills": p["fills"],
               "source": "bot" if p["bot"] == p["fills"] and p["fills"] else ("mixed" if p["bot"] else "manual")}
        s = settled.get(ticker)
        if s is None:
            if p["buys"] - p["sells"] > 1e-9:
                still_open.append(row)
            else:                                   # fully sold before settlement
                closed.append({**row, "closed_utc": "", "result": "sold", "payout": 0.0,
                               "proceeds": round(p["sale_proceeds"], 4),
                               "gain_loss": round(p["sale_proceeds"] - p["cost"], 4)})
            continue
        payout = _d(s.get("revenue")) / 100
        proceeds = payout + p["sale_proceeds"]
        closed.append({**row, "closed_utc": s.get("settled_time", ""), "result": s.get("market_result", ""),
                       "payout": round(payout, 4), "proceeds": round(proceeds, 4),
                       "gain_loss": round(proceeds - p["cost"], 4)})
        held = _d(s.get("yes_count_fp")) + _d(s.get("no_count_fp"))
        if abs(held - (p["buys"] - p["sells"])) > 0.005:
            notes.append(f"{ticker}: settlement says {held:g} contracts held, fills say {p['buys'] - p['sells']:g}")
        s_fee = _d(s.get("fee_cost"))
        if s.get("fee_cost") is not None and abs(s_fee - p["fees"]) > 0.005:
            notes.append(f"{ticker}: settlement fee ${s_fee:.4f} vs fills ${p['fees']:.4f}")
    for ticker in sorted(set(settled) - set(by_market)):
        s = settled[ticker]
        notes.append(f"{ticker}: settled with no fills on record (fills older than the API's cutoff, or a combo)")
        payout = _d(s.get("revenue")) / 100
        cost = _d(s.get("yes_total_cost_dollars")) + _d(s.get("no_total_cost_dollars"))
        closed.append({"ticker": ticker, "event_ticker": s.get("event_ticker", ""), "side": "", "opened_utc": "",
                       "closed_utc": s.get("settled_time", ""), "result": s.get("market_result", ""),
                       "contracts": _d(s.get("yes_count_fp")) + _d(s.get("no_count_fp")), "contracts_sold": 0.0,
                       "cost_basis": round(cost, 4), "payout": round(payout, 4), "proceeds": round(payout, 4),
                       "fees": round(_d(s.get("fee_cost")), 4), "gain_loss": round(payout - cost, 4), "fills": 0,
                       "source": "manual (from settlement only)"})
    return closed, still_open, notes


def summarize(closed: list[dict], year: int) -> list[dict]:
    """By month, then a total for the year, then the year split into the bot's positions and everything else."""
    rows = [r for r in closed if (r["closed_utc"] or r["opened_utc"])[:4] == str(year)]
    out = _totals(rows, by_month=True, label=str(year))
    out.append(_totals([r for r in rows if r.get("source") == "bot"], label=f"{year} bot")[-1])
    out.append(_totals([r for r in rows if r.get("source") != "bot"], label=f"{year} manual/mixed")[-1])
    return out


def _totals(rows: list[dict], by_month: bool = False, label: str = "") -> list[dict]:
    months: dict[str, dict] = defaultdict(lambda: {"positions": 0, "proceeds": 0.0, "cost_basis": 0.0, "fees": 0.0,
                                                   "gain_loss": 0.0, "wins": 0})
    for r in rows:
        m = months[(r["closed_utc"] or r["opened_utc"])[:7]]
        m["positions"] += 1
        m["wins"] += r["gain_loss"] > 0
        for k in ("proceeds", "cost_basis", "fees", "gain_loss"):
            m[k] += r[k]
    out = [{"period": k, **{kk: round(vv, 2) if isinstance(vv, float) else vv for kk, vv in v.items()}}
           for k, v in sorted(months.items())] if by_month else []
    total = {"period": label, "positions": sum(m["positions"] for m in months.values()),
             "wins": sum(m["wins"] for m in months.values())}
    for k in ("proceeds", "cost_basis", "fees", "gain_loss"):
        total[k] = round(sum(m[k] for m in months.values()), 2)
    return out + [total]


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


LEDGER_FIELDS = ["source", "ticker", "event_ticker", "side", "opened_utc", "closed_utc", "result", "contracts",
                 "contracts_sold", "cost_basis", "payout", "proceeds", "fees", "gain_loss", "fills"]
SUMMARY_FIELDS = ["period", "positions", "wins", "proceeds", "cost_basis", "fees", "gain_loss"]
OPEN_FIELDS = ["source", "ticker", "event_ticker", "side", "opened_utc", "contracts", "cost_basis", "fees", "fills"]


def build(out_dir: Path, fills: list[dict], settlements: list[dict], years: list[int] | None = None,
          bot_orders: set[str] = frozenset()) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    fills = merge_archive(out_dir / "fills.json", fills, fill_key)
    settlements = merge_archive(out_dir / "settlements.json", settlements, settlement_key)
    closed, still_open, notes = positions(fills, settlements, bot_orders)
    years = years or sorted({int((r["closed_utc"] or r["opened_utc"])[:4]) for r in closed}) or \
        [datetime.now(timezone.utc).year]
    for y in years:
        rows = [r for r in closed if (r["closed_utc"] or r["opened_utc"])[:4] == str(y)]
        write_csv(out_dir / f"ledger-{y}.csv", rows, LEDGER_FIELDS)
        write_csv(out_dir / f"summary-{y}.csv", summarize(closed, y), SUMMARY_FIELDS)
    write_csv(out_dir / "open-positions.csv", still_open, OPEN_FIELDS)
    (out_dir / "checks.txt").write_text("\n".join(notes) + ("\n" if notes else "no mismatches\n"))
    return {"fills": len(fills), "settlements": len(settlements), "closed": len(closed), "open": len(still_open),
            "years": {y: summarize(closed, y)[-3:] for y in years}, "mismatches": notes}


def main(argv: list[str] | None = None) -> int:
    from executor import live_auth_from_env
    from kalshi_client import KalshiRestClient

    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dir", default="/var/lib/tradingbot/tax")
    p.add_argument("--year", type=int, action="append", help="tax year(s) to write (default: every year with data)")
    p.add_argument("--db", default="/var/lib/tradingbot/lag_trades.db",
                   help="the bot's DB: its live_orders order ids mark which positions are the bot's")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    rest = KalshiRestClient(auth=live_auth_from_env())          # production reads only; no order path here
    fills = rest._paginate("/portfolio/fills", "fills", auth_required=True, limit=1000)
    settlements = rest._paginate("/portfolio/settlements", "settlements", auth_required=True, limit=1000)
    bot_orders: set[str] = set()
    if Path(args.db).exists():
        from database import TradeDB
        with TradeDB(args.db) as db:
            bot_orders = set(db.live_orders_df().order_id.dropna())
    r = build(Path(args.dir), fills, settlements, args.year, bot_orders)
    print(json.dumps(r, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
