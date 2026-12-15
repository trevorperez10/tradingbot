"""Research pages: the paper-hold detail agrees with the frozen module, every derived number is hand-checked, execution
evidence never invents a fill, and the API stays read-only. Synthetic records only."""

import math

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

import pmus_logger
import pmus_paper
import pmus_score
import pmus_trader
from webapi import app as webapp
from webapi import data, research

NOW = 1796700000.0
T0 = NOW - 5 * 86400


def trade(cid, side, ts, price, n, won, size_seen=10.0, size_age=1.0, start=None, settled=True):
    each = float(pmus_score.cost_of(price))
    full = float(pmus_score.cost_of(price, pmus_score.FULL_FEE))
    pay = n * float(won) if settled else None
    return dict(cid=cid, side=side, ts=ts, price=price, contracts=n, cost=n * each, fee=n * (each - price), full_cost=n * full,
                size_seen=size_seen, size_age=size_age, status="settled" if settled else "open", result_ts=ts + 3600 if settled else None,
                payout=pay, pnl=None if pay is None else pay - n * each, pnl_full=None if pay is None else pay - n * full,
                start_ts=start if start is not None else ts - 600)


# ---- Statistics by hand ---------------------------------------------------------------------------------------------

def test_ratio_stats_matches_frozen_stats_and_hand_numbers():
    # Match A: one trade, +5 on 5. Match B: two trades, -2 on 2 and -3 on 3 (-5 on 5 as a match).
    # Pooled r = 0 / 10 = 0. Clustered: residuals per match +5, -5 -> sqrt(50)/10 = 0.7071 (the frozen stats has no
    # n/(n-1) factor). Trade-level ("iid"): residuals +5, -2, -3 -> sqrt(38)/10 = 0.6164. Design effect (0.7071/0.6164)^2
    # = 50/38 = 1.3158; effective n = 3 / 1.3158 = 2.28. 95% interval 0 +/- 1.96 x 0.7071 = +/- 1.386.
    d = pd.DataFrame({"cid": ["A", "B", "B"], "pnl": [5.0, -2.0, -3.0], "cost": [5.0, 2.0, 3.0], "status": "settled"})
    s = research.ratio_stats(d)
    f = pmus_paper.stats(d)
    assert s["roi"] == pytest.approx(f["roi"]) == pytest.approx(0.0)
    assert s["se"] == pytest.approx(f["se"]) == pytest.approx(math.sqrt(50) / 10)
    assert s["se_iid"] == pytest.approx(math.sqrt(38) / 10)
    assert s["design_effect"] == pytest.approx(50 / 38)
    assert s["effective_n"] == pytest.approx(3 * 38 / 50)
    assert (s["ci_lo"], s["ci_hi"]) == (pytest.approx(-1.96 * math.sqrt(0.5)), pytest.approx(1.96 * math.sqrt(0.5)))


def test_one_match_has_no_interval():
    s = research.ratio_stats(pd.DataFrame({"cid": ["A"], "pnl": [1.0], "cost": [2.0]}))
    assert s["roi"] == pytest.approx(0.5) and math.isnan(s["se"]) and math.isnan(s["ci_lo"]) and math.isnan(s["effective_n"])


def test_drawdown_by_hand():
    # P&L 3, -5, 4, -6 -> cumulative 3, -2, 2, -4; peak 3 -> drawdowns 0, -5, -1, -7.
    dd, worst = research.drawdown(pd.Series([3.0, -5.0, 4.0, -6.0]))
    assert list(dd) == [0.0, -5.0, -1.0, -7.0] and worst == -7.0
    # The peak starts at 0: an account that only loses draws down from its start.
    assert research.drawdown(pd.Series([-2.0, -1.0]))[1] == -3.0


def test_buckets_cluster_within_each_bucket():
    # Price 0.40 bucket (35-50c): A +1 on 2, B -1 on 2 -> roi 0, se sqrt(1+1)/4. 0.70 bucket: C +3 on 3 -> one match, no SE.
    d = pd.DataFrame({"cid": ["A", "B", "C"], "price": [0.40, 0.45, 0.70], "pnl": [1.0, -1.0, 3.0], "cost": [2.0, 2.0, 3.0]})
    rows = {r["bucket"]: r for r in research.buckets(d, "price", research.PRICE_BINS, lambda a, b: f"{a:.2f}-{b:.2f}")}
    assert rows["0.35-0.50"]["matches"] == 2 and rows["0.35-0.50"]["roi"] == pytest.approx(0.0)
    assert rows["0.35-0.50"]["se"] == pytest.approx(math.sqrt(2) / 4)
    assert rows["0.65-0.80"]["roi"] == pytest.approx(1.0) and math.isnan(rows["0.65-0.80"]["se"])


# ---- Sensitivities by hand ------------------------------------------------------------------------------------------

def test_sensitivity_reprices_without_adding_fills():
    # Two settled trades on two matches, 10 contracts each at 0.50: A won, B lost.
    d = pd.DataFrame([trade("A", 0, T0, 0.50, 10, True), trade("B", 0, T0 + 60, 0.50, 10, False, size_seen=None)])
    d["book_age"] = [5.0, np.nan]
    each = float(pmus_score.cost_of(0.50))                     # 0.50 + 0.0695 x 0.25 x 0.30 = 0.50521...
    rows = {r["name"]: r for r in research.sensitivity(d)}
    base = rows["As recorded"]
    assert base["pnl"] == pytest.approx(10 - 20 * each) and base["cost"] == pytest.approx(20 * each)
    # 1c worse: cost +0.10 a trade -> pnl 10 - 20 x (each + 0.01)
    assert rows["Paid 1c worse"]["pnl"] == pytest.approx(10 - 20 * (each + 0.01))
    assert rows["Paid 1c worse"]["trades"] == base["trades"] == 2          # same trades, nothing added
    # Full fee: 0.0695 x 0.25 = 0.017375 a contract
    assert rows["Full fee (no rebate)"]["pnl"] == pytest.approx(10 - 20 * (0.50 + 0.017375))
    # 1 contract a trade: +1 - each and -each -> pooled (1 - 2 each) / (2 each), same ROI as base here (equal sizes)
    assert rows["1 contract a trade"]["roi"] == pytest.approx(base["roi"])
    # Measured size only drops the fallback trade; fresh book only drops the one with no reading
    assert rows["Measured size only"]["trades"] == 1 and rows["Measured size only"]["pnl"] == pytest.approx(10 - 10 * each)
    assert rows["Fresh book only (<= 10s)"]["trades"] == 1


def test_one_contract_view_removes_size_weighting():
    # A wins with 20 contracts, B loses with 2, both at 0.50. Dollar-weighted ROI is driven by A; one contract each
    # gives (1 - 2e) / 2e where e = cost a contract.
    d = pd.DataFrame([trade("A", 0, T0, 0.50, 20, True), trade("B", 0, T0 + 60, 0.50, 2, False)])
    e = float(pmus_score.cost_of(0.50))
    rows = {r["name"]: r for r in research.sensitivity(d)}
    assert rows["As recorded"]["roi"] == pytest.approx((20 - 22 * e) / (22 * e))
    assert rows["1 contract a trade"]["roi"] == pytest.approx((1 - 2 * e) / (2 * e))


# ---- The page on a synthetic database --------------------------------------------------------------------------------

@pytest.fixture
def db(tmp_path):
    path = tmp_path / "pmus.db"
    p = pmus_logger.PmusDB(str(path))
    p.conn.executescript(pmus_trader.SCHEMA)
    for cid, game, side0 in (("A", "cs2", 0), ("B", "cs2", 1), ("C", "dota2", 0), ("X", "r6", 0)):
        p.upsert_match(dict(cid=cid, slug=f"aec-{game}-{cid}", game=game, title=cid, name0=f"{cid}0", name1=f"{cid}1", side0=side0, start_ts=T0))
    trades = [trade("A", 0, T0 + 100, 0.60, 10, True), trade("B", 1, T0 + 200, 0.40, 5, False, size_seen=None, size_age=None),
              trade("C", 0, T0 + 300, 0.50, 8, False, settled=False)]
    sig = [  # cid, side, ts, fair, ask, edge, filled, fill_ts, fill_ask
        ("A", 0, T0 + 98.5, 0.66, 0.61, 0.07, 1, T0 + 100, 0.60),      # filled 1c better than the signal ask
        ("B", 1, T0 + 198.5, 0.45, 0.40, 0.09, 1, T0 + 200, 0.40),
        ("C", 0, T0 + 298.5, 0.55, 0.50, 0.06, 1, T0 + 300, 0.50),
        ("A", 1, T0 + 500, 0.45, 0.40, 0.05, 0, None, None),           # gone at the next poll
        ("X", 0, T0 + 50, 0.60, 0.50, 0.10, 1, T0 + 51.5, 0.50),       # minor game: never in the frozen account
    ]
    with p.conn:
        for t in trades:
            p.conn.execute(f"INSERT INTO pmus_paper ({', '.join(t)}) VALUES ({', '.join('?' * len(t))})", tuple(t.values()))
        for s in sig:
            p.conn.execute("INSERT INTO pmus_signals (cid, side, ts, fair, ask, edge, filled, fill_ts, fill_ask) VALUES (?,?,?,?,?,?,?,?,?)", s)
        # A: a book read 1s before the fill whose own transactTime was 20s earlier (cached); B: no reading
        p.conn.execute("INSERT INTO pmus_sizes (ts, cid, book_ts, bid, bid_size, ask, ask_size) VALUES (?, 'A', ?, 0.58, 5, 0.60, 10)",
                       (T0 + 99, pd.Timestamp(T0 + 79, unit="s", tz="UTC").isoformat()))
        # Real order on A's team 0 (us_side 0) 1.4s before the paper fill: asked 3, filled 2 at the same price
        p.conn.execute("INSERT INTO pmus_orders (mode, ts, cid, us_side, status, qty, fill_qty, fill_px, ask, latency_ms) "
                       "VALUES ('live', ?, 'A', 0, 'filled', 3, 2, 0.60, 0.60, 300)", (T0 + 98.6,))
        # A real order on B's other team must not match B's paper trade (B side 1 with side0 1 -> us_side 0)
        p.conn.execute("INSERT INTO pmus_orders (mode, ts, cid, us_side, status, qty, fill_qty, ask) VALUES ('live', ?, 'B', 1, 'unfilled', 4, 0, 0.62)", (T0 + 199,))
        p.conn.execute("INSERT INTO pmus_quotes VALUES (?, ?, 'A', 1, 0.5, 0.6, 0.5, 0.6)", (T0, T0))
    p.close()
    return data.Paths(pmus=str(path), mm=None, mmk=None, kalshi_ledger=None)


def test_page_agrees_with_the_frozen_module(db):
    r = research.research_paper_hold(db, NOW)
    t = pd.DataFrame([trade("A", 0, T0 + 100, 0.60, 10, True), trade("B", 1, T0 + 200, 0.40, 5, False, size_seen=None, size_age=None)])
    f = pmus_paper.stats(t)
    assert r["settled"]["matches"] == 2 and r["settled"]["trades"] == 2 and r["settled"]["positions"] == 2
    assert r["settled"]["pnl"] == pytest.approx(f["pnl"]) and r["settled"]["roi"] == pytest.approx(f["roi"])
    assert r["verdict"]["state"] == "collecting" and r["checkpoint"]["next_look"] == 300 and r["checkpoint"]["matches_to_go"] == 298
    assert r["checkpoint"]["days"] == pytest.approx(5.0)                  # from the logger's first row, not a process start
    assert r["open"] == {"trades": 1, "matches": 1, "cost": pytest.approx(8 * float(pmus_score.cost_of(0.50)))}
    assert r["evidence_call"]["level"] == "insufficient"
    assert r["rule"]["verified"] is True and r["rule"]["fingerprint"] == "7bdbccbf"


def test_execution_from_the_records_only(db):
    ex = research.research_paper_hold(db, NOW)["execution"]
    # Main games only: 4 signals (the r6 one is excluded), 3 persisted
    assert ex["signals"] == 4 and ex["signals_filled"] == 3 and ex["persistence_rate"] == pytest.approx(0.75)
    assert ex["fill_delay_s_median"] == pytest.approx(1.5)
    assert ex["fill_vs_signal_c"]["better"] == 1 and ex["fill_vs_signal_c"]["mean"] == pytest.approx(-1 / 3)
    assert ex["size_fallback_trades"] == 1 and ex["size_measured_share"] == pytest.approx(2 / 3)
    assert ex["book_age_s"]["median"] == pytest.approx(20.0)              # read at T0+99, book stamped T0+79
    real = ex["real"]
    assert real["paper_trades_with_real_order"] == 1 and real["real_filled"] == 1    # only A; B's real order was the other team
    assert real["real_contract_fill_fraction"] == pytest.approx(2 / 3)
    assert real["real_px_minus_paper_c"] == pytest.approx(0.0)


def test_breakdowns_and_daily(db):
    r = research.research_paper_hold(db, NOW)
    edges = {b["bucket"]: b["matches"] for b in r["breakdowns"]["edge"]}
    assert edges == {"6%-8%": 1, "8%-12%": 1}
    prices = {b["bucket"] for b in r["breakdowns"]["price"]}
    assert prices == {"35-50c", "50-65c"}
    assert r["daily"][-1]["cum"] == pytest.approx(r["settled"]["pnl"])


def test_missing_paper_table_is_none(tmp_path):
    path = tmp_path / "empty.db"
    import sqlite3
    sqlite3.connect(path).close()
    assert research.research_paper_hold(data.Paths(pmus=str(path), mm=None, mmk=None, kalshi_ledger=None), NOW) is None


def test_experiments_table_keeps_evidence_levels_and_fingerprints(db):
    e = research.research_experiments(db, NOW)
    ids = {r["id"]: r for r in e["rows"]}
    assert ids["pmus_paper_hold"]["fingerprint_state"] == "verified"
    assert ids["pmus_paper_hold"]["live_sample"]["matches"] == 2
    assert all(r["evidence"] in e["evidence_levels"] for r in e["rows"])
    assert e["multiple_testing"]["variants_recorded"] > 0


def test_routes_are_get_only_and_serve(db, monkeypatch):
    monkeypatch.setattr(data.Paths, "from_env", classmethod(lambda cls: db))
    webapp._cache.clear()
    c = TestClient(webapp.app)
    assert c.get("/api/research/pmus_paper_hold").status_code == 200
    assert c.get("/api/research/experiments").status_code == 200
    assert c.post("/api/research/experiments").status_code == 405


# ---- maker tests page (mm_sim / mmk_sim stored fills) ----------------------------------------------------------------

import sqlite3

import mm_sim
import mmk_sim

DAY = 86400.0
MK_START = 1_796_000_000.0


def fill(cid, k, lat, ts, cost, pnl, mark300, team=0, contracts=10, slug=None, grp="tennis", start=None):
    return {"cid": cid, "slug": slug or cid, "grp": grp, "k": k, "lat": lat, "team": team, "ts": ts, "price": cost / contracts,
            "contracts": contracts, "cost": cost, "pnl": pnl, "mark10": mark300, "mark60": mark300, "mark300": mark300,
            "start_ts": ts - 60 if start is None else start}


def maker_db(path, fills, kalshi=False, pending=None):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE mm_conn (ts REAL, feed TEXT, up INTEGER)")
    con.execute("INSERT INTO mm_conn VALUES (?, 'us', 1)", (MK_START,))
    f = pd.DataFrame(fills)
    if kalshi:
        f.to_sql("mk_fills", con, index=False)
        f.assign(k=f["k"]).to_sql("mk_fills2", con, index=False)
        con.execute("CREATE TABLE mk_scored (slug TEXT, ts REAL, fills INTEGER)")
    else:
        f.drop(columns=["slug", "grp"]).to_sql("mm_fills", con, index=False)
        con.execute("CREATE TABLE mm_scored (cid TEXT, ts REAL, fills INTEGER)")
        con.execute("CREATE TABLE mm_pending (k REAL, lat REAL, matches INTEGER, fills INTEGER, contracts INTEGER, cost REAL, "
                    "mark60 REAL, mark60_cost REAL, ts REAL)")
        for r in pending or []:
            con.execute("INSERT INTO mm_pending VALUES (?,?,?,?,?,?,?,?,?)", r)
    con.commit()
    con.close()
    return str(path)


def many_matches(n=120):
    """n matches a day apart in start order, one fill each at K 1c / 0.25s: +$1 on even, -$0.5 on odd ($10 cost)."""
    return [fill(f"m{i:03d}", 0.01, 0.25, MK_START + 3600 + i * 1800, 10.0, 1.0 if i % 2 == 0 else -0.5, 0.2) for i in range(n)]


def test_maker_grid_cell_by_hand(tmp_path):
    p = maker_db(tmp_path / "mm.db", [fill("A", 0.03, 0.25, MK_START + 100, 4.0, 2.0, 0.4),
                                      fill("B", 0.03, 0.25, MK_START + 200, 6.0, -1.0, -0.2)],
                 pending=[(0.03, 0.25, 2, 3, 30, 12.0, 0.6, 10.0, MK_START + 300)])
    t = research.maker_global(p, MK_START + 2 * DAY)
    cell = next(c for c in t["grid"] if c["k"] == 0.03 and c["lat"] == 0.25)
    assert (cell["matches"], cell["fills"], cell["contracts"]) == (2, 2, 20)
    assert cell["held"]["roi"] == pytest.approx(1.0 / 10.0)             # (2 - 1) / (4 + 6)
    assert cell["mark300"]["roi"] == pytest.approx(0.2 / 10.0)
    assert next(c for c in t["grid"] if c["k"] == 0.01 and c["lat"] == 0.25)["matches"] == 0
    assert t["pending"] == [pytest.approx({"k": 0.03, "matches": 2, "fills": 3, "contracts": 30, "cost": 12.0, "mark60_roi": 0.06,
                                           "ts": MK_START + 300})]


def test_maker_preview_is_the_frozen_procedure_and_never_the_verdict(tmp_path):
    fills = many_matches()
    p = maker_db(tmp_path / "mm.db", fills)
    early = research.maker_global(p, MK_START + 3 * DAY)
    assert early["verdict"]["verdict"] == "collecting" and early["verdict"]["k"] is None
    pv = early["preview"]
    assert pv["k"] == 0.01 and pv["matches"] == 120
    # test half = the 60 later-starting matches: 30 at +1, 30 at -0.5 on $600
    assert pv["test_held"]["roi"] == pytest.approx((30 * 1.0 - 30 * 0.5) / 600)
    direct = mm_sim.verdict(mm_sim.stored_cells(p), MK_START, MK_START + 7 * DAY + 1)
    assert pv["test_held"]["t"] == pytest.approx(direct["test_held"]["t"])
    assert early["at_last_look_if_same"]["held_t"] == pytest.approx(pv["test_held"]["t"] * math.sqrt(21 / 3))
    assert early["next_look_day"] == 7
    late = research.maker_global(p, MK_START + 8 * DAY)
    assert late["preview"] is None and late["verdict"]["look"] == 7 and late["next_look_day"] == 14


def test_round_trips_by_hand_and_same_as_the_sim():
    d = pd.DataFrame([fill("e", 0.02, 0.25, 1, 4.0, 0, 0, team=0, contracts=10, slug="s1"),
                      fill("e", 0.02, 0.25, 2, 3.0, 0, 0, team=1, contracts=6, slug="s1"),
                      fill("e", 0.02, 0.25, 3, 2.0, -2.0, 0, team=0, contracts=5, slug="s2")])
    d.loc[0, "pnl"], d.loc[1, "pnl"] = 2.0, -1.0
    r = research.round_trips(d)
    assert r["matched_share"] == pytest.approx(12 / 21)
    assert r["matched_pnl"] == pytest.approx(6 * (1 - 0.4 - 0.5))
    assert r["leftover_pnl"] == pytest.approx(-1.0 - 0.6)
    assert r == pytest.approx(mmk_sim.round_trips(d))


def test_kalshi_maker_keeps_the_control_out_of_the_verdict(tmp_path):
    fills = [fill("t1", 0.04, 0.25, MK_START + 100, 5.0, 1.0, 0.1, grp="tennis"),
             fill("x1", 0.04, 0.25, MK_START + 200, 5.0, -5.0, -0.5, grp="esports")]
    p = maker_db(tmp_path / "mmk.db", fills, kalshi=True)
    one, two = research.maker_kalshi(p, MK_START + DAY)
    assert (one["variant"], two["variant"]) == ("one-sided", "two-sided")
    lead = next(c for c in one["grid"] if c["k"] == 0.04 and c["lat"] == 0.25)
    ctl = next(c for c in one["control_grid"] if c["k"] == 0.04 and c["lat"] == 0.25)
    assert lead["held"]["roi"] == pytest.approx(0.2) and ctl["held"]["roi"] == pytest.approx(-1.0)
    assert {g["grp"]: g["control"] for g in one["groups"]} == {"esports": True, "tennis": False}
    assert len(two["round_trips"]) == 4


def test_maker_route_is_get_only(tmp_path, monkeypatch):
    paths = data.Paths(pmus=None, mm=maker_db(tmp_path / "mm.db", many_matches(10)),
                       mmk=maker_db(tmp_path / "mmk.db", many_matches(10), kalshi=True), kalshi_ledger=None)
    monkeypatch.setattr(data.Paths, "from_env", classmethod(lambda cls: paths))
    webapp._cache.clear()
    c = TestClient(webapp.app)
    r = c.get("/api/research/maker")
    assert r.status_code == 200 and [t["variant"] for t in r.json()["tests"]] == ["one-sided", "one-sided", "two-sided"]
    assert r.json()["tests"][0]["fingerprint_state"] == "verified"
    assert c.post("/api/research/maker").status_code == 405


def random_fills(seed=0, matches=400):
    """Several fills per match / team / cell, some with missing markouts, spread over time."""
    rng = np.random.default_rng(seed)
    out = []
    for i in range(matches):
        start = MK_START + 3600 + i * 3000
        grp = "esports" if i % 7 == 0 else ("tennis" if i % 2 else "soccer")
        for _ in range(int(rng.integers(1, 6))):
            k, lat = float(rng.choice([0.01, 0.02, 0.03, 0.04])), float(rng.choice([0.25, 0.5, 1.5]))
            n = int(rng.integers(1, 11))
            price = float(rng.uniform(0.2, 0.8))
            f = fill(f"m{i:03d}", k, lat, start + float(rng.uniform(0, 5000)), n * price, float(rng.normal(0, 3)),
                     float(rng.normal(0, 0.5)), team=int(rng.integers(0, 2)), contracts=n, slug=f"s{i:03d}", grp=grp, start=start)
            f["mark10"], f["mark60"] = float(rng.normal(0, 0.3)), float(rng.normal(0, 0.4))
            for h in ("mark10", "mark60", "mark300"):
                if rng.random() < 0.2:
                    f[h] = None
            out.append(f)
    return out


def _same_stats(a, b):
    for key in ("matches", "trades", "cost", "pnl", "roi", "se", "t"):
        x, y = a[key], b[key]
        assert (x != x and y != y) or x == pytest.approx(y), key


def test_summed_rows_give_the_frozen_codes_numbers(tmp_path):
    """The page sums fills in SQL (memory); every cell, the verdict and its $/day must equal the frozen code on raw rows."""
    fills = random_fills()
    p = maker_db(tmp_path / "mm.db", fills)
    now = MK_START + 15 * DAY
    t = research.maker_global(p, now)
    raw = mm_sim.stored_cells(p)
    for c in t["grid"]:
        s = mm_sim.cell_stats(raw[(c["k"], c["lat"])])
        assert (c["matches"], c["fills"], c["contracts"]) == (s["matches"], s["fills"], s.get("contracts", 0))
        if s["matches"]:
            _same_stats(c["held"], s["held"])
            for h in mm_sim.HORIZONS:
                _same_stats(c[f"mark{h}"], s[f"mark{h}"])
    v, direct = t["verdict"], mm_sim.verdict(raw, MK_START, now)
    assert v["verdict"] == direct["verdict"] and v["look"] == direct["look"] and v["k"] == direct["k"] is not None
    assert v["per_day"] == pytest.approx(direct["per_day"])
    for key in ("test_held", "test_mark300"):
        assert v[key]["t"] == pytest.approx(direct[key]["t"]) and v[key]["pnl"] == pytest.approx(direct[key]["pnl"])


def test_summed_rows_kalshi_cells_groups_and_round_trips(tmp_path):
    fills = random_fills(seed=1)
    p = maker_db(tmp_path / "mmk.db", fills, kalshi=True)
    now = MK_START + 15 * DAY
    one, two = research.maker_kalshi(p, now)
    raw = pd.DataFrame(fills).assign(status="settled")
    lead = raw[~raw["grp"].isin(mmk_sim.CONTROL)]
    cell = lambda d, k, lat: d[(d["k"].round(4) == k) & (d["lat"].round(4) == lat)].reset_index(drop=True)
    for c in one["grid"]:
        s = mm_sim.cell_stats(cell(lead, c["k"], c["lat"]))
        assert (c["matches"], c["fills"]) == (s["matches"], s["fills"])
        if s["matches"]:
            _same_stats(c["held"], s["held"])
            _same_stats(c["mark300"], s["mark300"])
    direct = mm_sim.verdict({(k, lat): cell(lead, k, lat) for k in mmk_sim.K_GRID for lat in mmk_sim.LAT_GRID}, MK_START, now)
    assert direct.get("k") is not None and one["verdict"]["k"] == direct["k"] and one["verdict"]["per_day"] == pytest.approx(direct["per_day"])
    prim = raw[raw["lat"].round(4) == mmk_sim.PRIMARY_LAT]
    for g in one["groups"]:
        x = prim[prim["grp"] == g["grp"]]
        for k, y in x.groupby("k"):
            _same_stats(g["by_k"][f"{k:.2f}"], pmus_paper.stats(y))
    for r in two["round_trips"]:
        exp = mmk_sim.round_trips(cell(lead, r["k"], mmk_sim.PRIMARY_LAT))
        assert {k: r[k] for k in exp} == pytest.approx(exp, nan_ok=True)
