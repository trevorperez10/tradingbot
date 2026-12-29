"""Do opening-range breakouts, volatility-compression breakouts or failed-breakout reversals make money in prediction markets?

    arch -x86_64 .venv/bin/python research/breakout/study.py dev OUT      # train + validation only; test rows are dropped on load
    arch -x86_64 .venv/bin/python research/breakout/study.py final OUT    # the test, once

RULE (fixed Dec 26 2026, before any return after any of these signals was looked at; only signal counts had been seen.)
Data, three separate books, never pooled:
  KALSHI   random settled markets closing Oct 1 - Dec 25 2026 (fetch.py: esports, tennis, team games, other sports, 11 non-sport
           categories), 1-minute bid / ask candles over the whole life. TRAIN closes in October, VALIDATION Nov 1-21, TEST from Nov 22.
  US       Polymarket US sports except esports, logged books in 10s bars, Dec 3-15, Kalshi as the other venue. By listed start: TRAIN Dec 3-7,
           VALIDATION Dec 8-10, TEST Dec 11-15.
  ESPORTS  Polymarket US esports, Dec 7-26, global Polymarket as the other venue. TRAIN starts before Dec 13, VALIDATION
           Dec 13-17, TEST from Dec 18.
  US and ESPORTS were used by earlier order-flow and gap studies; none looked at ranges or breakouts.
Eligible bars: two-sided quote, spread <= 10c, mid 3-97c, no feed drop within 60s; on Kalshi 1,000+ contracts already traded.
Ranges use mids of eligible bars only (80% of the window must be eligible). A break = mid at least 1c outside the range.
A. OPENING RANGE. High / low of the first 5 / 15 / 30 minutes after an anchor. Kalshi anchors: listing (first eligible quote), activity
   (1,000th contract), liquidity (spread <= 3c for 30 straight minutes), jump (5c+ in 5 minutes on 100+ contracts, one per 6h). Books: start
   (listed match start), jump (5c+ in 5 min with a trade, one per 15 min), leader_jump (the other venue moves 5c+ in 5 min: the outside
   information event). First break only, within 24h (Kalshi) / 1h (books) of the range. Buy the direction of the break.
B. COMPRESSION. New high / low of the last W (Kalshi 1h, 6h, 24h; books 5, 15, 30 min), one per W, when before the break the range
   ("compressed") or the realised volatility ("calm") was in the lowest fifth of the market's own earlier values (up to 4W of them,
   1.5W at least) and the market had moved 3c+ in that history. Buy the direction of the break.
C. FAILURE. After any break (compressed or not; opening ranges pooled), the mid comes back 1c+ inside the range within 60 min
   (Kalshi) / 5 min (books). Buy the opposite direction at that moment.
Filters, one at a time, known at entry. A and B: none; hold (stays outside 5 more minutes / 30s, entry then); volume (last 5 min / 1 min >= 3x the
   range's rate); quotes (the bid, or ask, itself is outside the range); B also big (2c+ and half the range width beyond); books also flow
   (net taker volume >= 50% our way in the last minute) and cross (other venue moved 1c+ our way in 5 min). C: none; quiet_vol (break
   on no more volume than the range's rate); no_quotes; repeat (second failure at the same level, within 2c and 3W; rolling ranges only); far (break
   went 4c+ outside); books also against (other venue moved < 0.5c the break's way).
Execution (execute.py): 10 contracts at the quote on arrival (next minute's close on Kalshi, 0.7s later on the books, at most the size
   shown), limit 1c above the quote seen, full taker fee (Kalshi 0.07 x the series' multiplier, Polymarket US 0.0695, x p(1-p); no rebate).
Main measure: value at the mid H after the signal, minus price and fee, over cost: what the position is worth if then held to the
   result, which costs nothing. That flatters a trader who sells: the round trip (sell at the bid, second fee) is reported beside it.
   H: Kalshi 1h, 6h, 24h; books 5, 15, 60 min. Pooled dollars, errors by event.
Choice: per book and strategy, the base x filter x H with the best VALIDATION t among those positive on TRAIN and VALIDATION with 50+
   events on each (30+ on Kalshi). None = the strategy fails there without a test.
PASS on TEST: return > 0 with t >= 3.0; both halves positive; positive without its 5 best events; held to the result > 0; t by
   calendar day >= 2.0; and at least two thirds of its neighbours (one of base, filter, H changed, 30+ test events) positive. Nine tests at t 3
   leave about a 1% chance of any false pass. A PASS earns a forward test, nothing more.
Baselines on the same books: random time and side; momentum (3c+ move over W, no range); the 3c gap to the other venue; no trade (0).
Descriptive, never a pass: every horizon, round trips, stops (far side of the range) and targets (1.5 widths, 3c+), resting entries (joining
   the bid; waiting at the broken edge), splits by category, price, spread, width, time, and the questions in answers.py.
END RULE
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

spec = importlib.util.spec_from_file_location("orderflow_study", Path(__file__).resolve().parents[1] / "orderflow" / "study.py")
_of = importlib.util.module_from_spec(spec)
spec.loader.exec_module(_of)
cl = _of.cl                                                       # pooled ratio with event-clustered error

d_ = lambda m, d: datetime(2026, m, d, tzinfo=timezone.utc).timestamp()
CUT = {"kalshi": (d_(11, 1), d_(11, 22)), "us": (1796688000, 1796947200), "esports": (d_(12, 13), d_(12, 18))}
HS = {"kalshi": (60, 360, 1440), "us": (5, 15, 60), "esports": (5, 15, 60)}
ALLH = {"kalshi": (15, 60, 360, 1440), "us": (1, 5, 15, 60), "esports": (1, 5, 15, 60)}
MIN_EV = {"kalshi": 30, "us": 50, "esports": 50}
LINES: list[str] = []


def say(s=""):
    print(s, flush=True)
    LINES.append(s)


def load(out, kind, final):
    d = pd.read_parquet(out / f"events_{kind}.parquet")
    a, b = CUT[kind]
    d["part"] = np.where(d["split_ts"] < a, "train", np.where(d["split_ts"] < b, "val", "test"))
    if not final:
        d = d[d["part"] != "test"]
    d = d.reset_index(drop=True)
    d["g"] = pd.factorize(d["event"])[0]
    d["day"] = (d["t"] // 86400).astype(int)
    for c in ("volume", "quotes", "big", "flow", "cross", "quiet_vol", "against", "repeat", "compressed", "calm"):
        d[c] = d[c].fillna(False).astype(bool)
    d["no_quotes"], d["far"] = ~d["quotes"], d["beyond"] >= 0.04 - 1e-9
    return d


def pnl(f, col, by="g", price="price", fee="fee", n="n"):
    f = f[(f[n] > 0) & f[col].notna()]
    if not len(f):
        return dict(r=np.nan, se=np.nan, t=np.nan, ev=0, n=0, usd=0.0, pnl=0.0, cents=np.nan, num=np.zeros(0), den=np.zeros(0))
    c = (f[n] * (f[price] + f[fee])).to_numpy(float)
    p = (f[n] * f[col]).to_numpy(float) - c
    return cl(p, c, pd.factorize(f[by])[0]) | dict(n=len(f), usd=c.sum(), pnl=p.sum(), cents=100 * p.sum() / f[n].sum())


def line(q):
    return f"{100 * q['r']:+6.2f}% +/- {100 * q['se']:5.2f} (t {q['t']:+5.2f}; {q['n']:6,} trades, {q['ev']:5,} events, {q['cents']:+.2f}c)"


def variants(d, kind):
    """(strategy, base, filter) -> rows."""
    books = kind != "kalshi"
    A = ["none", "hold", "volume", "quotes"] + (["flow", "cross"] if books else [])
    out = {}
    br, fl = d[d["kind"] == "break"], d[d["kind"] == "fail"]

    def pick(x, f):
        if f == "hold":
            return x[x["trig"] == "hold"]
        x = x[x["trig"] == "plain"]
        return x if f == "none" else x[x[f]]

    for base, x in br[br["strat"] == "orb"].groupby("base"):
        for f in A:
            out["A", base, f] = pick(x, f)
    for (base,), x in br[br["strat"] == "roll"].groupby(["base"]):
        for m in ("compressed", "calm"):
            for f in A + ["big"]:
                out["B", f"{base} {m}", f] = pick(x[x[m]], f)
    for base, x in [("orb", fl[fl["strat"] == "orb"])] + list(fl[fl["strat"] == "roll"].groupby("base")):
        for f in ["none", "quiet_vol", "no_quotes", "far"] + (["repeat"] if base != "orb" else []) + (["against"] if books else []):
            out["C", base, f] = pick(x, f)
    return out


def judge(f, h, nb):
    q, r = pnl(f, f"mk{h}"), pnl(f, "res")
    st = f.groupby("g")["split_ts"].first()
    a, b = (pnl(f[f["g"].isin(st[k].index)], f"mk{h}")["r"] for k in (st < st.median(), st >= st.median()))
    rest = q["num"][np.argsort(q["num"])[::-1][5:]].sum()
    day = pnl(f, f"mk{h}", "day")
    share = np.mean([x > 0 for x in nb]) if nb else np.nan
    ok = q["r"] > 0 and q["t"] >= 3 and min(a, b) > 0 and rest > 0 and r["r"] > 0 and day["t"] >= 2 and share >= 2 / 3
    return ok, q, r, (a, b), rest, day, share


def neighbours(V, key, h, kind):
    s, base, f = key
    out = []
    for k, x in V.items():
        if k[0] != s:
            continue
        same = (k[1] == base) + (k[2] == f)
        for hh in HS[kind]:
            if same + (hh == h) == 2:
                q = pnl(x, f"mk{hh}")
                if q["ev"] >= 30:
                    out.append(q["r"])
    return out


def drawdown(f, col):
    p = f["n"] * (f[col] - f["price"] - f["fee"])
    c = p.iloc[np.argsort(f["t"].to_numpy())].cumsum()
    return float((c.cummax().clip(lower=0) - c).max())


def book(out, kind, final):
    d = load(out, kind, final)
    H = HS[kind]
    say(f"\n{'=' * 120}\n{kind.upper()}: " + "; ".join(f"{p} {x['event'].nunique():,} events" for p, x in d.groupby("part", sort=False)))
    V = {p: variants(d[d["part"] == p], kind) for p in d["part"].unique()}
    grid = []
    for k in V["train"]:
        for h in H:
            a, b = pnl(V["train"][k], f"mk{h}"), pnl(V["val"].get(k, d.iloc[:0]), f"mk{h}")
            r = dict(s=k[0], base=k[1], filter=k[2], h=h, train=a["r"], train_t=a["t"], train_ev=a["ev"], val=b["r"], val_t=b["t"], val_ev=b["ev"], val_rt=pnl(V["val"].get(k, d.iloc[:0]), f"rt{h}")["r"])
            if final and k in V["test"]:
                c = pnl(V["test"][k], f"mk{h}")
                r.update(test=c["r"], test_t=c["t"], test_ev=c["ev"], test_rt=pnl(V["test"][k], f"rt{h}")["r"])
            grid.append(r)
    grid = pd.DataFrame(grid)
    grid.to_csv(out / f"grid_{kind}_{'final' if final else 'dev'}.csv", index=False)
    m = MIN_EV[kind]
    ev = d[d["part"] == ("test" if final else "val")]
    say(f"\nBaselines, {'TEST' if final else 'VALIDATION'}")
    for (s, base), x in ev[ev["kind"] == "base"].groupby(["strat", "base"]):
        for h in H:
            say(f"  {s:9}{base:8}{h:5} min  {line(pnl(x, f'mk{h}'))}   round trip {100 * pnl(x, f'rt{h}')['r']:+.2f}%")
    for s, name in (("A", "OPENING RANGE"), ("B", "COMPRESSION"), ("C", "FAILURE")):
        g = grid[grid["s"] == s]
        big = g[(g["train_ev"] >= m) & (g["val_ev"] >= m)]
        good = big[(big["train"] > 0) & (big["val"] > 0)].sort_values("val_t", ascending=False)
        say(f"\n{name}: {len(g)} variants, {len(big)} with enough events; positive on train {(big['train'] > 0).sum()}, on validation {(big['val'] > 0).sum()}, on both {len(good)}; "
            f"median return {100 * big['train'].median():+.2f}% / {100 * big['val'].median():+.2f}%")
        if not len(good):
            say("  -> nothing to test: FAIL")
        for r in good.head(4).itertuples():
            say(f"    {r.base:22}{r.filter:10}{r.h:5} min  train {100 * r.train:+.2f}% (t {r.train_t:+.1f}, {r.train_ev})  val {100 * r.val:+.2f}% (t {r.val_t:+.1f}, {r.val_ev}), round trip {100 * r.val_rt:+.2f}%")
        if not final:
            continue
        ge = g[g["test_ev"] >= 30]
        say(f"  TEST, all {len(ge)} variants with 30+ events: {(ge['test'] > 0).sum()} positive, median {100 * ge['test'].median():+.2f}%, best t {ge['test_t'].max():+.1f}; round trips positive {(ge['test_rt'] > 0).sum()}")
        if not len(good):
            continue
        p = good.iloc[0]
        key, h = (s, p["base"], p["filter"]), int(p["h"])
        f = V["test"].get(key, d.iloc[:0])
        f = f[f["n"] > 0]
        if f["g"].nunique() < 30:
            say(f"  PICK {key} {h} min: only {f['g'].nunique()} test events: FAIL (too few)")
            continue
        ok, q, res, hv, rest, day, share = judge(f, h, neighbours(V["test"], key, h, kind))
        x = f["n"] * (f[f"mk{h}"] - f["price"] - f["fee"])
        rt = f["n"] * (f[f"rt{h}"] - f["price"] - f["fee"])
        days = (f["t"].max() - f["t"].min()) / 86400
        c = (f["n"] * (f["price"] + f["fee"])).sum()
        say(f"  PICK {key[1]} / {key[2]} / {h} min on TEST: {'PASS' if ok else 'FAIL'}\n    value        {line(q)}\n    round trip   {line(pnl(f, f'rt{h}'))}\n    held         {line(res)}\n"
            f"    halves {100 * hv[0]:+.2f}% / {100 * hv[1]:+.2f}%; without best 5 events ${rest:+.2f} of ${q['pnl']:+.2f}; t by day {day['t']:+.2f} ({day['ev']} days); neighbours positive {share:.0%}\n"
            f"    win {(x > 0).mean():.0%} (round trip {(rt > 0).mean():.0%}), average winner / loser {100 * (x[x > 0] / f['n'][x > 0]).mean():+.1f}c / {100 * (x[x <= 0] / f['n'][x <= 0]).mean():+.1f}c; max drawdown ${drawdown(f, f'mk{h}'):.0f} on ${c:,.0f} bought; "
            f"{len(f) / days:.1f} trades a day; filled {len(f) / max(len(V['test'][key]), 1):.0%} of signals")
        f.to_parquet(out / f"trades_{kind}_{s}.parquet")


def main():
    final, out = sys.argv[1] == "final", Path(sys.argv[2])
    for k in sys.argv[3:] or ("esports", "us", "kalshi"):
        book(out, k, final)
    (out / f"report_{sys.argv[1]}{'_' + '_'.join(sys.argv[3:]) if len(sys.argv) > 3 else ''}.txt").write_text("\n".join(LINES) + "\n")


if __name__ == "__main__":
    main()
