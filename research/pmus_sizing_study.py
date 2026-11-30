"""Which sizing rule should the Polymarket US gap trade use? (Nov 30 2026)

    .venv/bin/python research/pmus_sizing_study.py /var/tmp/pmus_hist /var/tmp/lag_esports

RULE, FIXED BEFORE RUNNING (written before any of these numbers were seen):
- Data: the hold-to-the-end buys of research/pmus_cap_backtest.py (matches up to Nov 7, 60s fill I), one team per
  match (the first team bought; Polymarket US holds one side), held to the result, rebated fee.
- Train = the earliest 60% of matches by start time; test = the rest. The test half is reported, never used to choose.
- Every rule sizes in fractions of current equity E (scale-free) with a liquidity cap of 25 contracts a buy at E = $1,000
  (the paper account's cap; books show ~10 at the best ask, ~110 within 2c).
- Each match's result is a return on equity g = P&L / E. Equity compounds over matches in start order.
- Objective: median log growth per match over a day-block bootstrap (1,000 draws) on train. Constraint: the bootstrap
  chance of a max drawdown over 20% of equity within the train period must be <= 10%. The chosen rule is the one with the
  highest median train log growth that meets the constraint; its test numbers are then reported beside every other rule.
- Calibration (rules *_cal) uses only train: lambda = pooled train return / mean apparent edge of train buys, then the
  Kelly fair is cost x (1 + lambda x apparent edge).

Candidates:
  paper      25 contracts a buy until 5% of E in the match (the frozen paper account, one side)
  stage1     0.5% of E a buy until 2% of E (flat $5 / $20 at about $250)
  qk         quarter Kelly on the apparent edge, whole match position, <= 5% of E a match (the live trader's rule)
  qk_cal     quarter Kelly on the calibrated edge, same caps
  hk_cal     half Kelly on the calibrated edge, same caps
  first_x    x of E on the first gap of each match only (x = 0.5%, 1%, 2%, 3%)
  spread_x   x of E split equally over the first three gaps of a match (x = 1%, 2%, 3%)
"""
import math, sys
import numpy as np, pandas as pd
sys.path.insert(0, "research")
import pmus_cap_backtest as C

LIQ_CONTRACTS, REF_E, MATCH_CAP = 25, 1000.0, 0.05
TRAIN_SHARE, DRAWS, DD_LIMIT, DD_MAX_P = 0.6, 1000, 0.20, 0.10


def one_side(y):
    first = y.groupby("m").j.transform("first")
    return y[y.j == first].copy()


def match_returns(y, rule, x=None, lam=None):
    """Return g per match (P&L as a fraction of equity), sizing each buy in E units."""
    out = {}
    for m, b in y.groupby("m", sort=False):
        held = pnl = 0.0
        for k, r in enumerate(b.itertuples()):
            liq = LIQ_CONTRACTS * r.cost / REF_E
            if rule == "paper":
                d = min(liq, MATCH_CAP - held)
            elif rule == "stage1":
                d = min(0.005, 0.02 - held)
            elif rule in ("qk", "qk_cal", "hk_cal"):
                fair = r.fair if rule == "qk" else min(r.cost * (1 + lam * (r.fair / r.cost - 1)), 0.99)
                fstar = max((fair - r.cost) / (1 - r.cost), 0.0)
                d = min((0.5 if rule == "hk_cal" else 0.25) * fstar - held, MATCH_CAP - held)
            elif rule == "first":
                d = x if k == 0 else 0.0
            elif rule == "spread":
                d = x / 3 if k < 3 else 0.0
            d = max(min(d, liq), 0.0)
            if d <= 0:
                continue
            held += d
            pnl += d / r.cost * r.won - d
        out[m] = (held, pnl)
    g = pd.DataFrame.from_dict(out, orient="index", columns=["stake", "g"])
    return g


def evaluate(g, starts, rng):
    g = g.join(starts).sort_values("st")
    g["day"] = pd.to_datetime(g.st, unit="s", utc=True).dt.floor("D")
    days = [d.g.to_numpy() for _, d in g.groupby("day")]
    lg = np.log1p(np.clip(g.g.to_numpy(), -0.999, None))
    path = np.cumsum(lg)
    dd = 1 - np.exp(path - np.maximum.accumulate(np.concatenate([[0], path]))[1:]).min()
    growth, ddp = [], []
    for _ in range(DRAWS):
        s = np.concatenate([days[i] for i in rng.integers(0, len(days), len(days))])
        p = np.cumsum(np.log1p(np.clip(s, -0.999, None)))
        growth.append(p[-1] / len(s))
        ddp.append(1 - np.exp((p - np.maximum.accumulate(np.concatenate([[0], p]))[1:]).min()))
    st_, gg = g.stake.sum(), g.g.sum()
    roi = gg / st_ if st_ else math.nan
    se = math.sqrt(((g.g - roi * g.stake) ** 2).sum()) / st_ if st_ else math.nan
    return {"matches": len(g), "stake/match": g.stake.mean(), "ROI": roi, "t": roi / se if se else math.nan,
            "growth/match (bp)": 1e4 * np.median(growth), "end multiple": math.exp(path[-1]),
            "max DD": dd, "P(DD>20%)": float(np.mean(np.array(ddp) > DD_LIMIT)), "sd/match": g.g.std()}


def main(U, H):
    pd.set_option("display.width", 250)
    y = one_side(C.buys(U, H, 60, "I"))
    starts = y.groupby("m").start_ts.first().rename("st")
    cut = starts.quantile(TRAIN_SHARE)
    tr, te = y[y.m.map(starts) <= cut], y[y.m.map(starts) > cut]
    lam = float((tr.won.sum() - tr.cost.sum()) / tr.cost.sum() / (tr.fair / tr.cost - 1).mean())
    print(f"{y.m.nunique()} matches, one side; train {tr.m.nunique()} (to {pd.to_datetime(cut, unit='s'):%b %d}), test {te.m.nunique()}; "
          f"calibration lambda (train) = {lam:.3f}")
    rules = [("paper", None), ("stage1", None), ("qk", None), ("qk_cal", None), ("hk_cal", None)] + \
            [("first", x) for x in (0.005, 0.01, 0.02, 0.03)] + [("spread", x) for x in (0.01, 0.02, 0.03)]
    rows = {}
    for half, d in (("train", tr), ("test", te)):
        rng = np.random.default_rng(0)
        for rule, x in rules:
            name = rule + (f"_{x:.1%}" if x else "")
            rows[(name, half)] = evaluate(match_returns(d, rule, x, lam), starts, rng)
    t = pd.DataFrame(rows).T
    tr_t = t.xs("train", level=1)
    ok = tr_t[tr_t["P(DD>20%)"] <= DD_MAX_P]
    pick = ok["growth/match (bp)"].astype(float).idxmax() if len(ok) else None
    fmt = {"stake/match": "{:.2%}", "ROI": "{:+.1%}", "t": "{:.2f}", "growth/match (bp)": "{:.2f}", "end multiple": "{:.3f}",
           "max DD": "{:.1%}", "P(DD>20%)": "{:.0%}", "sd/match": "{:.2%}", "matches": "{:.0f}"}
    for half in ("train", "test"):
        print(f"\n== {half}")
        h = t.xs(half, level=1).copy()
        for c, f in fmt.items():
            h[c] = h[c].map(lambda v: f.format(v))
        print(h.to_string())
    print(f"\nCHOSEN on train (highest median log growth with P(DD>20%) <= {DD_MAX_P:.0%}): {pick}")
    if pick:
        r = t.loc[(pick, "test")]
        print(f"its test result: growth {r['growth/match (bp)']:.2f} bp/match, ROI {r['ROI']:+.1%} (t {r['t']:.2f}), max DD {r['max DD']:.1%}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
