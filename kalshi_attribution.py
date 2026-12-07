"""Bot / manual attribution of Kalshi real-money fills, from the bot's own order log and Kalshi's fills (read-only).

    python kalshi_attribution.py extract --db archive_copy/lag_trades.db --out tax/attribution/kalshi_bot_orders.json
    python kalshi_attribution.py reconcile --orders .../kalshi_bot_orders.json --fills tax/fills.json \
        --settlements tax/settlements.json --out tax/attribution

Why: the tax ledger marked the Kalshi lag bot's positions by matching fills to `live_orders.order_id` in
lag_trades.db. That DB was deleted on the server on Dec 6 2026 (it is in archive/lag_trades.db.gz), and the ledger has
called every position `manual` since. This module rebuilds the attribution without touching the ledger or its archive.

Identifiers. Kalshi returns its own `order_id` when it accepts an order (HTTP 201); the bot logged it in
`live_orders.order_id`, and every fill Kalshi reports carries the `order_id` it came from. That exact match is the only
evidence used for "bot". Nothing is inferred from ticker, size, price or timing alone.

Classes, per fill:
  bot      the fill's order_id is an order the bot logged as accepted
  manual   the fill's order_id is not in the bot's log, and no bot send of unknown outcome could have produced it
  unknown  a send whose outcome the bot never learned (5xx, timeout, no response: no order_id logged) went to the same
           market, same side, at most UNKNOWN_WINDOW_S before the fill, at a limit the fill price is within. That order
           may have reached the book. Kalshi's order lookup by client_order_id could settle it; until then, unknown.
A definite rejection (4xx, e.g. 409 trading_is_paused) places nothing and can't explain a fill.
Fills before the bot's first logged send are manual (there was no bot order to match). Fills after the log's last row
are classed `manual` with their own reason code (`after_bot_log`), so they can be reviewed separately.

Positions (one per market ticker, as the tax ledger has them): bot when every fill is bot, manual when every fill is
manual, mixed when both and none unknown, unknown when any fill is unknown. P&L comes from tax_ledger.positions, so the
numbers are the ledger's own.

Checks (written to report.txt, never "fixed"): duplicate fill ids with different content, bot orders logged as filled
with no exchange fills (or a different contract count), exchange fills on a bot order the log has as unfilled, and the
tax ledger's own settlement-vs-fills notes.

Safety: inputs are opened read-only and never modified. Output files are written to a temp name and renamed, contents are
deterministic for the same inputs (sorted rows, no run timestamps), so a rerun produces byte-identical files. Nothing
here imports executor.py or sends anything.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import tax_ledger

UNKNOWN_WINDOW_S = 120.0        # how long after an unknown-outcome send a fill could still be that order (IOC: seconds)
CLOCK_SLACK_S = 2.0             # fills timestamped slightly before our send time (clock skew between us and Kalshi)
DEFINITE_REJECT = range(400, 500)
ORDER_FIELDS = ["live_id", "client_order_id", "created_ts", "ticker", "price", "count", "status", "http_status",
                "order_id", "fill_count", "cost", "error_code"]


# --------------------------------------------------------------------------------------------------------------------
# Extract (run once where the archive is decompressed)
# --------------------------------------------------------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def extract(db_path: Path, db_sha256: str | None = None) -> dict:
    """The bot's real-money order log from lag_trades.db (read-only), every row including stopped and errored sends."""
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT live_id, client_order_id, created_ts, ticker, price, count, status, http_status, order_id, "
                           "fill_count, cost, error FROM live_orders ORDER BY created_ts, live_id").fetchall()
    finally:
        con.close()
    orders = []
    for r in rows:
        d = dict(zip(ORDER_FIELDS[:-1] + ["error"], r))
        err = d.pop("error")
        try:
            d["error_code"] = json.loads(err).get("code") if err else None
        except (ValueError, AttributeError):
            d["error_code"] = str(err)[:80]
        orders.append(d)
    return {"source": {"file": db_path.name, "table": "live_orders", "sha256": db_sha256 or sha256_file(db_path), "rows": len(orders)},
            "orders": orders}


# --------------------------------------------------------------------------------------------------------------------
# Reconcile (pure)
# --------------------------------------------------------------------------------------------------------------------

@dataclass
class Result:
    fills: list[dict]                          # one row per distinct fill, with class and reason
    positions: list[dict]                      # one row per market, with class and the ledger's P&L fields
    discrepancies: list[str] = field(default_factory=list)
    summary: dict = field(default_factory=dict)


def _fill_side(f: dict) -> str:
    return f.get("outcome_side") or f.get("side") or "yes"


def _fill_price(f: dict) -> float:
    return tax_ledger._d(f.get("yes_price_dollars") if _fill_side(f) == "yes" else f.get("no_price_dollars"))


def _fill_ts(f: dict) -> float:
    return tax_ledger._ts(f).timestamp()


def dedupe_fills(fills: list[dict]) -> tuple[list[dict], list[str]]:
    """Exact duplicates (same fill_id, same content) collapse to one; same id with different content is a discrepancy and
    the fill is kept once (first seen) so no contracts are double counted."""
    seen: dict[str, dict] = {}
    notes, dupes = [], Counter()
    for f in fills:
        k = tax_ledger.fill_key(f)
        if k in seen:
            dupes[k] += 1
            if json.dumps(seen[k], sort_keys=True) != json.dumps(f, sort_keys=True):
                notes.append(f"fill {k}: appears more than once with different content (first copy kept)")
            continue
        seen[k] = f
    if dupes:
        notes.append(f"{sum(dupes.values())} duplicate fill rows collapsed ({len(dupes)} fill ids)")
    return list(seen.values()), notes


def unknown_outcome(o: dict) -> bool:
    """A send that may have been placed but whose order id we never got (5xx, timeout, no response)."""
    if o.get("order_id"):
        return False
    if o.get("status") == "stopped":
        return False                           # stopped by our own limits before sending
    hs = o.get("http_status")
    return not (hs is not None and int(hs) in DEFINITE_REJECT)


def order_side(o: dict) -> str:
    """The bot only ever bought YES on the side's own market (Create Order V2, side "bid")."""
    return "yes"


def reconcile(orders: list[dict], fills: list[dict], settlements: list[dict]) -> Result:
    fills, notes = dedupe_fills(fills)
    accepted = {o["order_id"]: o for o in orders if o.get("order_id")}
    pending = [o for o in orders if unknown_outcome(o)]
    sent = [o for o in orders if o.get("status") != "stopped"]
    log_start = min((o["created_ts"] for o in sent), default=None)
    log_end = max((o["created_ts"] for o in orders), default=None)

    rows = []
    for f in sorted(fills, key=lambda f: (_fill_ts(f), tax_ledger.fill_key(f))):
        ts, oid, tk = _fill_ts(f), f.get("order_id"), f["ticker"]
        if oid and oid in accepted:
            cls, why = "bot", "order_id"
        else:
            cand = [o for o in pending if o["ticker"] == tk and order_side(o) == _fill_side(f)
                    and (f.get("action") or "buy") == "buy"
                    and o["created_ts"] - CLOCK_SLACK_S <= ts <= o["created_ts"] + UNKNOWN_WINDOW_S
                    and (o.get("price") is None or _fill_price(f) <= o["price"] + 1e-9)]
            if cand:
                cls, why = "unknown", "possible_lost_response:" + ",".join(sorted(o["live_id"] for o in cand))
            elif log_start is None or ts < log_start:
                cls, why = "manual", "before_bot_log"
            elif ts > log_end:
                cls, why = "manual", "after_bot_log"
            else:
                cls, why = "manual", "order_id_not_in_bot_log"
        rows.append({"fill_id": tax_ledger.fill_key(f), "order_id": oid, "ticker": tk, "created_time": f.get("created_time"),
                     "action": f.get("action") or "buy", "side": _fill_side(f), "count": tax_ledger._d(f.get("count_fp")),
                     "price": _fill_price(f), "fee": tax_ledger._d(f.get("fee_cost")), "class": cls, "reason": why})

    # Bot log vs exchange fills, order by order.
    got = defaultdict(float)
    for r in rows:
        if r["order_id"]:
            got[r["order_id"]] += r["count"]
    fill_min = min((_fill_ts(f) for f in fills), default=None)
    for oid, o in sorted(accepted.items(), key=lambda kv: (kv[1]["created_ts"], kv[0])):
        logged = float(o.get("fill_count") or 0)
        ex = got.get(oid, 0.0)
        if abs(logged - ex) > 0.005:
            if ex == 0 and fill_min is not None and o["created_ts"] < fill_min:
                notes.append(f"bot order {oid} ({o['ticker']}): logged {logged:g} filled, predates the fills archive")
            else:
                notes.append(f"bot order {oid} ({o['ticker']}, {o['live_id']}): logged {logged:g} contracts filled, exchange fills {ex:g}")

    # Positions: the ledger's own P&L, with our class.
    by_ticker = defaultdict(list)
    for r in rows:
        by_ticker[r["ticker"]].append(r["class"])
    bot_ids = set(accepted)
    closed, still_open, ledger_notes = tax_ledger.positions(fills, settlements, bot_ids)
    positions = []
    for p, state in [(p, "closed") for p in closed] + [(p, "open") for p in still_open]:
        classes = set(by_ticker.get(p["ticker"], []))
        if not classes:
            cls = "unknown"                    # settled with no fills on record: nothing to match
        elif "unknown" in classes:
            cls = "unknown"
        elif classes == {"bot"}:
            cls = "bot"
        elif classes == {"manual"}:
            cls = "manual"
        else:
            cls = "mixed"
        positions.append({**{k: v for k, v in p.items() if k != "source"}, "state": state, "class": cls,
                          "bot_fills": by_ticker[p["ticker"]].count("bot"), "manual_fills": by_ticker[p["ticker"]].count("manual"),
                          "unknown_fills": by_ticker[p["ticker"]].count("unknown"), "ledger_source": p.get("source")})
    positions.sort(key=lambda p: (p.get("opened_utc") or "", p["ticker"]))
    notes += [f"ledger: {n}" for n in ledger_notes]

    fc, pc = Counter(r["class"] for r in rows), Counter(p["class"] for p in positions)
    gl = defaultdict(float)
    for p in positions:
        if p["state"] == "closed":
            gl[p["class"]] += float(p.get("gain_loss") or 0)
    summary = {"fills": dict(sorted(fc.items())), "fill_reasons": dict(sorted(Counter(r["reason"].split(":")[0] for r in rows).items())),
               "positions": dict(sorted(pc.items())), "closed_gain_loss": {k: round(v, 4) for k, v in sorted(gl.items())},
               "bot_orders_accepted": len(accepted), "bot_sends_unknown_outcome": len(pending),
               "bot_log_start": log_start, "bot_log_end": log_end, "discrepancies": len(notes)}
    return Result(rows, positions, notes, summary)


# --------------------------------------------------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------------------------------------------------

FILL_FIELDS = ["fill_id", "order_id", "ticker", "created_time", "action", "side", "count", "price", "fee", "class", "reason"]
POSITION_FIELDS = ["class", "state", "ticker", "event_ticker", "side", "opened_utc", "closed_utc", "result", "contracts",
                   "contracts_sold", "cost_basis", "payout", "proceeds", "fees", "gain_loss", "fills", "bot_fills",
                   "manual_fills", "unknown_fills", "ledger_source"]


def _csv(rows: list[dict], fields: list[str]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def _write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def write(out: Path, res: Result, source: dict) -> None:
    """attribution_fills.csv, attribution_positions.csv, report.txt. Never writes outside `out`."""
    out.mkdir(parents=True, exist_ok=True)
    _write(out / "attribution_fills.csv", _csv(res.fills, FILL_FIELDS))
    _write(out / "attribution_positions.csv", _csv(res.positions, POSITION_FIELDS))
    lines = ["Kalshi bot / manual attribution (kalshi_attribution.py). Bot = exact Kalshi order_id match to the bot's log.",
             f"bot log: {json.dumps(source, sort_keys=True)}", f"summary: {json.dumps(res.summary, sort_keys=True)}", "",
             f"discrepancies ({len(res.discrepancies)}):"] + [f"  {d}" for d in res.discrepancies]
    unk = [p for p in res.positions if p["class"] == "unknown"]
    lines += ["", f"unknown positions ({len(unk)}):"] + [f"  {p['ticker']}: {p['unknown_fills']} unknown fill(s), gain/loss {p.get('gain_loss', '')}" for p in unk]
    _write(out / "report.txt", "\n".join(lines) + "\n")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("extract", help="copy the bot's order log out of a (decompressed) lag_trades.db")
    e.add_argument("--db", required=True)
    e.add_argument("--sha256", help="checksum of the DB if already known (skips hashing ~14 GB)")
    e.add_argument("--out", required=True)
    r = sub.add_parser("reconcile", help="attribute every fill and position")
    r.add_argument("--orders", required=True)
    r.add_argument("--fills", required=True)
    r.add_argument("--settlements", required=True)
    r.add_argument("--out", required=True)
    a = p.parse_args(argv)
    if a.cmd == "extract":
        out = Path(a.out)
        if out.exists():
            raise SystemExit(f"{out} exists: the extract is a preserved record, not overwritten (move it aside first)")
        out.parent.mkdir(parents=True, exist_ok=True)
        _write(out, json.dumps(extract(Path(a.db), a.sha256), indent=1, sort_keys=True) + "\n")
        print(f"wrote {out}")
        return 0
    log = json.loads(Path(a.orders).read_text())
    res = reconcile(log["orders"], json.loads(Path(a.fills).read_text()), json.loads(Path(a.settlements).read_text()))
    write(Path(a.out), res, log["source"])
    print(json.dumps(res.summary, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
