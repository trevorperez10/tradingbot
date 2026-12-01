"""Tax records for Polymarket US real money, built from the exchange's own activity feed (read-only).

    python pmus_tax_ledger.py [--dir /var/lib/tradingbot/tax-pmus] [--year 2026] [--db /var/lib/tradingbot/pmus.db]

Needs the user's Polymarket US key (PMUS_LIVE_KEY_ID + PMUS_LIVE_SECRET_PATH) for signed GETs only: this module has
no order path (`PmusReader` can only GET), so it can't place an order. Each run:
  1. Fetches `/v1/portfolio/activities` (trades, position resolutions, fee rebates, deposits, withdrawals, bonuses),
     newest first, until it reaches records already archived, and merges them into `activities.json` in `--dir`
     (keyed by trade id / market + resolution time / transaction id). The archive is the record: the feed has no date
     filter, and exchanges move old records around.
  2. Writes, per tax year (by the date a position resolved):
     ledger-YEAR.csv    one row per resolved market position, marked bot / manual (the bot's by order id from
                        `pmus_orders`): market, team held, opened, closed, contracts, cost basis (position cost +
                        commissions charged on its trades), proceeds (cost + the exchange's realized P&L, so a void's
                        partial payout is included), commissions, gain/loss
     summary-YEAR.csv   by month and for the year: gains, commissions, and separately the weekly taker-fee rebates and
                        any bonuses (cash paid by the exchange, not part of a position)
     cash-YEAR.csv      every deposit, withdrawal, rebate and bonus with its date and status
     open-positions.csv markets traded without a resolution yet
  3. Lists in checks.txt: busted trades (reversed by the exchange), markets whose traded contracts don't match the
     position at resolution, and markets with sales before resolution (their basis is the position's cost then).

How the gain is figured is not tax advice. Polymarket US is a CFTC-regulated exchange; whether these are event
contracts, swaps or something else for tax is unsettled, and a tax professional decides how to report them. The
ledger gives complete, exchange-sourced numbers to reconcile against Polymarket US's own statements.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import requests

log = logging.getLogger(__name__)
BASE = "https://api.polymarket.us"
CASH_TYPES = {"ACTIVITY_TYPE_ACCOUNT_DEPOSIT": "deposit", "ACTIVITY_TYPE_ACCOUNT_ADVANCED_DEPOSIT": "deposit",
              "ACTIVITY_TYPE_ACCOUNT_WITHDRAWAL": "withdrawal", "ACTIVITY_TYPE_TAKER_FEE_REBATE": "taker fee rebate",
              "ACTIVITY_TYPE_REFERRAL_BONUS": "referral bonus", "ACTIVITY_TYPE_LIQUIDITY_PROGRAM": "liquidity program",
              "ACTIVITY_TYPE_TRANSFER": "transfer"}
INCOME = {"taker fee rebate", "referral bonus", "liquidity program"}


def _d(x: Any) -> float:
    if isinstance(x, dict):
        x = x.get("value")
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _date(s: str | None) -> str:
    return (s or "")[:19].replace("T", " ")


class PmusReader:
    """Signed GETs on the user's Polymarket US account. No write method exists here."""

    def __init__(self, auth, session: requests.Session | None = None, timeout: float = 15.0):
        self.auth, self.session, self.timeout = auth, session or requests.Session(), timeout

    def get(self, path: str, **params: Any) -> dict:
        r = self.session.get(BASE + path, params=params or None, headers=self.auth.headers("GET", path), timeout=self.timeout)
        r.raise_for_status()
        return r.json()


def key(a: dict) -> str:
    t = a.get("type", "")
    if a.get("trade"):
        return f"trade|{a['trade'].get('id')}"
    if a.get("positionResolution"):
        r = a["positionResolution"]
        return f"resolution|{r.get('marketSlug')}|{r.get('updateTime')}"
    b = a.get("accountBalanceChange") or {}
    return f"{t}|{b.get('transactionId') or json.dumps(a, sort_keys=True)[:200]}"


def when(a: dict) -> str:
    if a.get("trade"):
        return a["trade"].get("createTime") or ""
    if a.get("positionResolution"):
        return a["positionResolution"].get("updateTime") or ""
    b = a.get("accountBalanceChange") or {}
    return b.get("createTime") or b.get("updateTime") or ""


def fetch_new(get: Callable[..., dict], known: set[str], max_pages: int = 500) -> list[dict]:
    """Page the activity feed (newest first) until a page holds only records already in the archive."""
    out, cursor = [], None
    for _ in range(max_pages):
        d = get("/v1/portfolio/activities", limit=100, **({"cursor": cursor} if cursor else {}))
        page = d.get("activities") or []
        out += page
        cursor = d.get("nextCursor")
        if d.get("eof", True) or not cursor or (page and all(key(a) in known for a in page)):
            break
    return out


def merge(path: Path, new: list[dict]) -> list[dict]:
    old = json.loads(path.read_text()) if path.exists() else []
    m = {key(a): a for a in old}
    m.update({key(a): a for a in new})                 # a newer copy (e.g. a trade later busted) replaces the old one
    out = sorted(m.values(), key=when)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, indent=1))
    tmp.replace(path)
    return out


def _execution(trade: dict) -> dict:
    """Our side of a trade: the aggressor execution when we took, else the passive one."""
    return (trade.get("aggressorExecution") if trade.get("isAggressor", True) else trade.get("passiveExecution")) or {}


def ledger(acts: list[dict], bot_orders: set[str] = frozenset()) -> tuple[list[dict], list[dict], list[dict], list[str]]:
    """(closed positions, open positions, cash rows, notes)."""
    mk: dict[str, dict] = defaultdict(lambda: {"opened": None, "fees": 0.0, "net": 0.0, "trades": 0, "bot": 0, "title": "",
                                               "team": ""})
    notes, cash, closed = [], [], []
    for a in acts:
        tr = a.get("trade")
        if tr:
            if tr.get("state") == "TRADE_STATE_BUSTED":
                notes.append(f"busted trade {tr.get('id')} on {tr.get('marketSlug')} ({_date(tr.get('createTime'))}): left out")
                continue
            ex = _execution(tr)
            o = ex.get("order") or {}
            p = mk[tr.get("marketSlug") or o.get("marketSlug")]
            n = _d(ex.get("lastShares"))
            buy = o.get("side") == "ORDER_SIDE_BUY"
            p["net"] += n if buy else -n
            p["fees"] += _d(ex.get("commissionNotionalCollected"))
            p["trades"] += 1
            p["bot"] += o.get("id") in bot_orders
            p["opened"] = p["opened"] or tr.get("createTime")
            md = o.get("marketMetadata") or {}
            p["title"] = p["title"] or md.get("title", "")
            p["team"] = p["team"] or md.get("outcome", "")
            continue
        r = a.get("positionResolution")
        if r:
            slug, b, af = r.get("marketSlug"), r.get("beforePosition") or {}, r.get("afterPosition") or {}
            p = mk.pop(slug, None) or {"opened": None, "fees": 0.0, "net": 0.0, "trades": 0, "bot": 0, "title": "", "team": ""}
            contracts = _d(b.get("netPositionDecimal"))
            md = b.get("marketMetadata") or {}
            long_ = r.get("side") == "POSITION_RESOLUTION_SIDE_LONG" or contracts > 0
            title = md.get("title") or p["title"]
            team = md.get("outcome") or p["team"]
            if not long_ and " vs. " in title:                       # a short holds the other team
                a_, b_ = title.split(" vs. ", 1)
                team = b_ if team == a_ else a_ if team == b_ else f"against {team}"
            cost = _d(b.get("cost"))
            gain_before_fees = _d(af.get("realized"))
            if abs(abs(p["net"]) - abs(contracts)) > 1e-6 and p["trades"]:
                notes.append(f"{slug}: trades in the archive net {p['net']:+.4f} contracts, position at resolution {contracts:+.4f}")
            if _d(b.get("realized")):
                notes.append(f"{slug}: {_d(b.get('realized')):+.4f} realized before resolution (sales); basis is the position's cost then")
            closed.append({"market": slug, "title": title, "team_held": team, "who": "bot" if p["bot"] else ("manual" if p["trades"] else "unknown"),
                           "opened_utc": _date(p["opened"]), "closed_utc": _date(r.get("updateTime")), "contracts": round(abs(contracts), 4),
                           "cost_basis": round(cost + p["fees"], 4), "proceeds": round(cost + gain_before_fees, 4),
                           "commissions": round(p["fees"], 4), "gain_loss": round(gain_before_fees - p["fees"], 4)})
            continue
        t = CASH_TYPES.get(a.get("type"))
        if t:
            b = a.get("accountBalanceChange") or {}
            cash.append({"date_utc": _date(b.get("createTime") or b.get("updateTime")), "type": t, "amount": _d(b.get("amount")),
                         "status": (b.get("status") or "").replace("ACCOUNT_BALANCE_CHANGE_STATUS_", "").lower(),
                         "transaction_id": b.get("transactionId", "")})
    still_open = [{"market": s, "title": p["title"], "who": "bot" if p["bot"] else "manual", "opened_utc": _date(p["opened"]),
                   "net_contracts": round(p["net"], 4), "commissions": round(p["fees"], 4)} for s, p in mk.items() if abs(p["net"]) > 1e-9]
    return closed, still_open, cash, notes


def summarize(closed: list[dict], cash: list[dict], year: int) -> list[dict]:
    rows = []
    months = sorted({r["closed_utc"][:7] for r in closed if r["closed_utc"][:4] == str(year)} |
                    {c["date_utc"][:7] for c in cash if c["date_utc"][:4] == str(year)})
    for label, pick in [(m, m) for m in months] + [(str(year), str(year))]:
        cl = [r for r in closed if r["closed_utc"].startswith(pick)]
        inc = [c for c in cash if c["date_utc"].startswith(pick) and c["type"] in INCOME and c["status"] == "completed"]
        rows.append({"period": label, "positions": len(cl), "bot_positions": sum(r["who"] == "bot" for r in cl),
                     "cost_basis": round(sum(r["cost_basis"] for r in cl), 2), "proceeds": round(sum(r["proceeds"] for r in cl), 2),
                     "commissions": round(sum(r["commissions"] for r in cl), 2), "gain_loss": round(sum(r["gain_loss"] for r in cl), 2),
                     "fee_rebates": round(sum(c["amount"] for c in inc if c["type"] == "taker fee rebate"), 2),
                     "bonuses": round(sum(c["amount"] for c in inc if c["type"] != "taker fee rebate"), 2)})
    return rows


LEDGER_FIELDS = ["market", "title", "team_held", "who", "opened_utc", "closed_utc", "contracts", "cost_basis", "proceeds", "commissions", "gain_loss"]
SUMMARY_FIELDS = ["period", "positions", "bot_positions", "cost_basis", "proceeds", "commissions", "gain_loss", "fee_rebates", "bonuses"]
CASH_FIELDS = ["date_utc", "type", "amount", "status", "transaction_id"]
OPEN_FIELDS = ["market", "title", "who", "opened_utc", "net_contracts", "commissions"]


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


def build(out_dir: Path, new: list[dict], years: list[int] | None = None, bot_orders: set[str] = frozenset()) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    acts = merge(out_dir / "activities.json", new)
    closed, still_open, cash, notes = ledger(acts, bot_orders)
    years = years or sorted({int(r["closed_utc"][:4]) for r in closed if r["closed_utc"]} |
                            {int(c["date_utc"][:4]) for c in cash if c["date_utc"]}) or [datetime.now(timezone.utc).year]
    for y in years:
        write_csv(out_dir / f"ledger-{y}.csv", [r for r in closed if r["closed_utc"][:4] == str(y)], LEDGER_FIELDS)
        write_csv(out_dir / f"summary-{y}.csv", summarize(closed, cash, y), SUMMARY_FIELDS)
        write_csv(out_dir / f"cash-{y}.csv", [c for c in cash if c["date_utc"][:4] == str(y)], CASH_FIELDS)
    write_csv(out_dir / "open-positions.csv", still_open, OPEN_FIELDS)
    (out_dir / "checks.txt").write_text("\n".join(notes) + ("\n" if notes else "no mismatches\n"))
    return {"activities": len(acts), "resolved_positions": len(closed), "open": len(still_open), "cash_rows": len(cash),
            "years": {y: summarize(closed, cash, y)[-1] for y in years}, "notes": len(notes)}


def bot_order_ids(db: str) -> set[str]:
    if not Path(db).exists():
        return set()
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return {r[0] for r in con.execute("SELECT order_id FROM pmus_orders WHERE mode = 'live' AND order_id IS NOT NULL")}
    except sqlite3.OperationalError:
        return set()
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    from executor import pmus_auth_from_env

    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dir", default="/var/lib/tradingbot/tax-pmus")
    p.add_argument("--year", type=int, action="append", help="tax year(s) to write (default: every year with data)")
    p.add_argument("--db", default="/var/lib/tradingbot/pmus.db", help="the trader's DB: live order ids mark the bot's positions")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    out = Path(args.dir)
    known = {key(a) for a in json.loads((out / "activities.json").read_text())} if (out / "activities.json").exists() else set()
    new = fetch_new(PmusReader(pmus_auth_from_env()).get, known)
    r = build(out, new, args.year, bot_order_ids(args.db))
    print(json.dumps(r, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
