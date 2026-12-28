"""Who wins consistently on Polymarket tennis, and how do they trade? Public fills, Aug 10 - Nov 8 2026 (copytrade_tennis.db).

    python research/tennis_wallets.py load DB OUT      # sqlite -> compact parquet (one pass)
    python research/tennis_wallets.py run OUT          # selection, out-of-sample check, profiles -> OUT/report.txt

RULE (fixed Dec 15 2026, before any wallet's P&L in this data was computed here. Don't change it after looking.)
P&L of a wallet in a match = cash from its fills + final position x result. Selling shares never bought counts as minting a
pair, which nets out exactly. Venue fees, maker rebates and liquidity rewards aren't in the data; a taker-fee sensitivity
(0.03 x p x (1 - p) a share) is reported beside it. Within a transaction the largest row is the taker (checked 259/259 on esports).
Matches: closed, complete, with a winner; ordered by scheduled start; first 60% = SELECT, last 40% = CHECK.
Consistent winner in SELECT, all of:
  - 60+ matches traded, on 20+ different days
  - t >= 3 on per-match P&L sums, and t >= 3 on per-day P&L sums (matches on one day are related)
  - profitable in >= 70% of the weeks it traded (4+ weeks)
  - the best 3 matches give <= 25% of total P&L, so no one-off score
CHECK: the selected wallets' later P&L is the evidence, never the SELECT figures. Skill is shown if, among selected wallets
with 20+ CHECK matches, the pooled CHECK return on volume is > 0 with t >= 3 by day AND the share of wallets positive beats
that of unselected wallets with the same activity minimum (60 / 20 matches) by 3+ standard errors.
Groups are by how they trade, decided by these cut-offs on SELECT fills (dollar-weighted), in this order:
  sniper: >= 50% of dollars bought at 95c+ or sold at 5c-;  maker: >= 60% of dollars resting;  taker: <= 40%;  else mixed.
Copying is out of scope (tested Nov 2026, fails). A style found here is a hypothesis, never a trading rule.
END RULE
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd


def load(db: str, out: str) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq
    O = Path(out)
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    m = pd.read_sql("SELECT condition_id, title, game, league, outcome0, outcome1, start_ts, winner, volume, slug FROM poly_matches "
                    "WHERE closed = 1 AND trades_complete = 1 AND winner IS NOT NULL AND start_ts IS NOT NULL ORDER BY start_ts", con)
    m["mid"] = np.arange(len(m), dtype="int32")
    m.to_parquet(O / "matches.parquet")
    mid = dict(zip(m.condition_id, m.mid))
    wid: dict[str, int] = {}
    name: dict[int, str] = {}
    w = None
    cur = con.execute("SELECT substr(trade_key, 3, 16), wallet, condition_id, outcome_index, side, price, size, ts, name FROM poly_trades")
    n = 0
    while rows := cur.fetchmany(400_000):
        tx, wal, cond, oi, side, px, sz, ts, nm = zip(*rows)
        ws = []
        for a, b in zip(wal, nm):
            k = wid.setdefault(a, len(wid))
            if b and k not in name:
                name[k] = b
            ws.append(k)
        d = pd.DataFrame({"tx": np.array([int(x, 16) for x in tx], dtype="uint64"), "w": np.array(ws, dtype="int32"),
                          "mid": np.array([mid.get(c, -1) for c in cond], dtype="int32"), "oi": np.array(oi, dtype="int8"),
                          "buy": np.array([s == "BUY" for s in side]), "p": np.array(px, dtype="float32"),
                          "q": np.array(sz, dtype="float64"), "ts": np.array(ts, dtype="int64")})
        d = d[d.mid >= 0]
        t = pa.Table.from_pandas(d, preserve_index=False)
        w = w or pq.ParquetWriter(O / "fills.parquet", t.schema)
        w.write_table(t)
        n += len(d)
    w.close()
    inv = sorted(wid, key=wid.get)
    pd.DataFrame({"wallet": inv, "name": [name.get(i) for i in range(len(inv))]}).to_parquet(O / "wallets.parquet")
    print(len(m), "matches", n, "fills", len(wid), "wallets")


def tstat(sum_, sq, n):
    m = sum_ / n
    v = (sq / n - m ** 2) * n / (n - 1)
    return m / np.sqrt(v / n)


def agg(wm: pd.DataFrame) -> pd.DataFrame:
    """Per-wallet consistency from wallet-match rows (w, mid, day, week, pnl, vol, fee)."""
    g = wm.assign(sq=wm.pnl ** 2).groupby("w")
    a = g.agg(matches=("mid", "size"), pnl=("pnl", "sum"), sq=("sq", "sum"), vol=("vol", "sum"), fee=("fee", "sum"), winm=("pnl", lambda x: (x > 0).mean()))
    a["t_match"] = tstat(a.pnl, a.sq, a.matches)
    for u in ("day", "week"):
        d = wm.groupby(["w", u]).pnl.sum().reset_index()
        x = d.assign(sq=d.pnl ** 2, pos=d.pnl > 0).groupby("w").agg(n=("pnl", "size"), s=("pnl", "sum"), sq=("sq", "sum"), pos=("pos", "mean"))
        a[f"{u}s"], a[f"t_{u}"], a[f"{u}_pos"] = x.n, tstat(x.s, x.sq, x.n), x.pos
    top = wm.sort_values("pnl", ascending=False).groupby("w").head(3).groupby("w").pnl.sum()
    a["top3"] = top / a.pnl.where(a.pnl > 0)
    a["roi"] = a.pnl / a.vol
    return a.drop(columns="sq")


def prepare(O: Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    m = pd.read_parquet(O / "matches.parquet")
    f = pd.read_parquet(O / "fills.parquet")
    f = f.sort_values(["tx", "mid", "q"], ascending=[True, True, False], kind="stable")
    f["taker"] = ~f.duplicated(["tx", "mid"])
    f["usd"] = f.p * f.q
    win = m.winner.to_numpy()[f.mid]
    sgn = np.where(f.buy, 1.0, -1.0)
    f["pnl"] = sgn * f.q * ((f.oi.to_numpy() == win) - f.p)          # same sum as cash + final position x result
    f["fee"] = np.where(f.taker, 0.03 * f.p * (1 - f.p) * f.q, 0.0)
    f = f.sort_values(["mid", "ts"], kind="stable").reset_index(drop=True)
    wm = f.groupby(["w", "mid"], sort=False).agg(pnl=("pnl", "sum"), vol=("usd", "sum"), fee=("fee", "sum"), fills=("q", "size")).reset_index()
    d = (m.start_ts // 86400).to_numpy()
    wm["day"], wm["week"] = d[wm.mid], d[wm.mid] // 7
    cut = int(len(m) * 0.6)
    wm["check"] = wm.mid >= cut
    return m, f, wm


def pooled(wm: pd.DataFrame, ws, net: bool = False) -> dict:
    x = wm[wm.w.isin(ws)]
    d = x.assign(v=x.pnl - x.fee * net).groupby("day")[["v", "vol"]].sum()
    roi = d.v.sum() / d.vol.sum()
    n = len(d)
    se = np.sqrt(((d.v - roi * d.vol) ** 2).sum() * n / (n - 1)) / d.vol.sum()
    return dict(pnl=d.v.sum(), vol=d.vol.sum(), roi=roi, t=roi / se, days_pos=(d.v > 0).mean())


def run(out: str) -> None:
    pd.set_option("display.width", 250, "display.max_columns", 50, "display.max_rows", 200)
    O = Path(out)
    m, f, wm = prepare(O)
    names = pd.read_parquet(O / "wallets.parquet").name
    cut = int(len(m) * 0.6)
    print(f"{len(m)} matches, SELECT to {pd.to_datetime(m.start_ts[cut], unit='s')}; total pnl of all wallets {wm.pnl.sum():,.0f}; volume {wm.vol.sum():,.0f}")
    S, C = agg(wm[~wm.check]), agg(wm[wm.check])
    act = S[(S.matches >= 60) & (S.days >= 20)]
    q = act[(act.t_match >= 3) & (act.t_day >= 3) & (act.weeks >= 4) & (act.week_pos >= .7) & (act.top3 <= .25)]
    s = f[f.mid < cut]
    sn = ((s.buy & (s.p >= .95)) | (~s.buy & (s.p <= .05))) * s.usd.where(s.buy, s.q * (1 - s.p))
    x = pd.DataFrame({"w": s.w, "usd": s.usd, "rest": s.usd * ~s.taker, "sn": sn, "base": s.usd.where(s.buy, s.q * (1 - s.p))}).groupby("w").sum()
    style = pd.Series(np.select([x.sn / x.base >= .5, x.rest / x.usd >= .6, x.rest / x.usd <= .4], ["sniper", "maker", "taker"], "mixed"), index=x.index)
    act = act.assign(style=style, sel=act.index.isin(q.index)).join(C.add_prefix("c_"))
    print(f"wallets {len(S)}, active {len(act)}, selected {len(q)}; t_match >= 3 expected by luck among active ~{len(act) * .00135:.1f}")
    e = act[act.c_matches >= 20]
    def line(lab, g):
        if len(g) == 0:
            return
        pos = (g.c_pnl > 0).mean()
        c, n = pooled(wm[wm.check], g.index), pooled(wm[wm.check], g.index, True)
        print(f"{lab:22s} n {len(g):4d} | CHECK positive {pos:5.0%}, t_match>=2 {(g.c_t_match >= 2).mean():4.0%} | pooled ${c['pnl']:>11,.0f} on ${c['vol']:>12,.0f} "
              f"= {c['roi']:+.2%} t {c['t']:.1f}; days+ {c['days_pos']:.0%}; after taker fee {n['roi']:+.2%} t {n['t']:.1f}")
    line("selected", e[e.sel]); line("not selected", e[~e.sel])
    a, b = (e[e.sel].c_pnl > 0), (e[~e.sel].c_pnl > 0)
    pp = (a.sum() + b.sum()) / (len(a) + len(b))
    print(f"share-positive gap {(a.mean() - b.mean()) / np.sqrt(pp * (1 - pp) * (1 / len(a) + 1 / len(b))):.1f} SE")
    for st in ("sniper", "maker", "mixed", "taker"):
        line(st + " selected", e[e.sel & (e["style"] == st)]); line(st + " rest", e[~e.sel & (e["style"] == st)])
    show = act[act.sel].assign(name=names.reindex(act[act.sel].index).str[:20]).sort_values("c_pnl", ascending=False)
    print(show[["name", "style", "matches", "pnl", "vol", "roi", "t_match", "t_day", "week_pos", "top3", "c_matches", "c_pnl", "c_roi", "c_t_match", "c_t_day", "c_week_pos"]]
          .round({"pnl": 0, "vol": 0, "c_pnl": 0, "roi": 4, "c_roi": 4, "t_match": 1, "t_day": 1, "week_pos": 2, "top3": 2, "c_t_match": 1, "c_t_day": 1, "c_week_pos": 2}).to_string())
    big = act.assign(tot=act.pnl + act.c_pnl.fillna(0), name=names.reindex(act.index).str[:20]).sort_values("tot", ascending=False).head(20)
    print("biggest total winners (active wallets)\n", big[["name", "style", "sel", "tot", "t_match", "c_t_match", "top3", "week_pos", "roi", "c_roi"]].round(3).to_string())
    act.to_parquet(O / "active.parquet")


if __name__ == "__main__":
    load(*sys.argv[2:4]) if sys.argv[1] == "load" else run(sys.argv[2])
