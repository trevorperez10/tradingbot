"""The funding-carry rule's constants must say what its frozen docstring says."""
import ast
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    import sys
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "research" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


def test_rule_constants_match_the_docstring():
    m = load("funding_carry")
    doc = ast.get_docstring(ast.parse((ROOT / "research" / "funding_carry.py").read_text()))
    assert m.H_GRID == (0.0, 0.10, 0.20, 0.30) and "H in {0 (always in), 10%, 20%, 30%}" in doc
    assert (m.SPOT_FEE_S1, m.PERP_FEE_S1) == (0.0010, 0.0005) and "spot taker 0.10%" in doc and "perp taker\n  0.05%" in doc
    assert (m.SPOT_FEE_S2, m.PERP_FEE_S2) == (0.0090, 0.0010)
    assert m.SLIP == {"BTCUSDT": 0.0002, "ETHUSDT": 0.0002, "SOLUSDT": 0.0005}
    assert m.LEVERAGE == 3.0 and "at 3x" in doc
    assert (m.RESET_LOSS_FRAC, m.LIQ_LOSS_FRAC, m.LIQ_FEE) == (0.5, 0.9, 0.01)
    assert (m.TRAIN_END, m.TEST_START, m.END_TS[:10]) == ("2023-12-31", "2024-01-01", "2026-11-30")
    assert (m.T_PASS, m.MAX_DD, m.MAX_STRESS_LOSS) == (2.5, 0.10, 0.05)
    assert all(a in doc for a, _ in m.STRESS) and m.OUTAGE_MIN == 60
    assert (m.B_ENTER, m.B_EXIT, m.HL_FEE) == (0.10, 0.05, 0.00045)


def test_research_scripts_place_no_orders():
    for name in ("funding_carry.py", "funding_fetch.py"):
        p = ROOT / "research" / name
        if not p.exists():
            continue
        src = p.read_text()
        assert "executor" not in src and "/order" not in src.lower() and "api_key" not in src.lower()


def test_fetch_normalises_ms_and_us_times_and_headers():
    import io, zipfile
    import pandas as pd
    f = load("funding_fetch")
    assert f.to_seconds(pd.Series([1704067200000, 1735689600000000])).tolist() == [1704067200, 1735689600]
    for body in ("open_time,open,high,low,close,v\n1704067200000,1,2,0.5,1.5,9\n", "1704067200000,1,2,0.5,1.5,9\n"):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("x.csv", body)
        d = f.read_zip_csv(b.getvalue(), 5)
        assert len(d) == 1 and d.iloc[0].tolist() == [1704067200000, 1, 2, 0.5, 1.5]


# ---- the simulator, by hand -----------------------------------------------------------------------------------------

import numpy as np
import pandas as pd
import pytest

D0 = 1_704_067_200          # 2024-01-01 00:00 UTC
DAY = 86400


def bars(days=3, px=100.0, start=D0):
    ts = np.arange(start, start + days * DAY, 60, dtype="int64")
    return pd.DataFrame({"ts": ts, "open": px, "high": px, "low": px, "close": px})


def funding(rate, days=3, iv=8, start=D0):
    ts = np.arange(start, start + days * DAY, iv * 3600, dtype="int64")
    return pd.DataFrame({"symbol": "BTCUSDT", "ts": ts, "interval_h": iv, "rate": rate})


def sim(spot, perp, fund, H, fees=(0.0010, 0.0005), end=D0 + 2 * DAY - 60):
    m = load("funding_carry")
    return m.simulate_asset("BTCUSDT", m.Bars.of(spot), m.Bars.of(perp), fund, H, fees, end)


def test_always_in_collects_funding_after_entry_costs():
    d, b = sim(bars(), bars(), funding(0.0001), 0.0)
    q = 0.75 / 100                                   # notional 0.75 of capital at $100
    entry = q * 100 * (0.0010 + 0.0005) + q * 200 * 0.0002
    f = 0.0001 * q * 100
    # day 0: entry at 00:01; settlements 08:00, 16:00 and next 00:00 (booked before the day record)
    assert d["pnl"].iloc[0] == pytest.approx(-entry + 3 * f)
    assert d["pnl"].iloc[1] == pytest.approx(2 * f)  # data ends Jan 2 23:59: settlements 08:00, 16:00
    assert b.entries == 1 and b.resets == [] and b.liqs == []
    assert d["in_s"].iloc[0] == DAY - 60 and d["in_s"].iloc[1] == DAY


def test_threshold_entry_waits_for_a_trailing_rate_and_exits_below_half():
    d, b = sim(bars(), bars(), funding(0.0001), 0.20)     # 10.95% a year < 20%: never in
    assert b.entries == 0 and d["pnl"].abs().sum() == 0
    fd = funding(0.0003)                                     # 32.85% a year
    fd.loc[fd["ts"] >= D0 + DAY, "rate"] = 0.00005           # 5.5% from day 1: trailing mean falls under 10% later
    d, b = sim(bars(), bars(), fd, 0.20, end=D0 + 3 * DAY - 60)
    assert b.entries == 1                                    # first settlement has no trailing rate; enters at 08:01
    assert d["in_s"].iloc[0] == DAY - 8 * 3600 - 60
    # day1 16:00 trailing (0.0003 + 2 x 0.00005) / 3 = 14.6% a year: stays in; day2 00:00 5.5% < 10%: out at 00:01
    assert b.qty == 0 and d["in_s"].iloc[1] == DAY and d["in_s"].iloc[2] == 60


def test_liquidation_at_the_minute_high_then_reentry():
    perp = bars()
    k = perp.index[perp["ts"] == D0 + 5 * 3600][0]
    perp.loc[k, "high"] = 130.1                              # liquidation price 100 x (1 + 0.9 / 3) = 130
    d, b = sim(bars(), perp, funding(0.0), 0.0)
    q = 0.75 / 100
    assert b.liqs == [D0 + 5 * 3600]
    assert b.comp["liq_fee"] == pytest.approx(-q * 130 * 0.01)
    assert b.comp["price"] == pytest.approx(-q * 30)
    assert b.entries == 2                                    # back in at 08:01
    entry = q * 100 * 0.0015 + q * 200 * 0.0002
    liq_exit = q * 100 * 0.0010 + q * 100 * 0.0002
    assert d["pnl"].iloc[0] == pytest.approx(-entry - q * 30 - q * 130 * 0.01 - liq_exit - entry)


def test_daily_reset_when_the_perp_loss_passes_half_the_margin():
    spot, perp = bars(), bars()
    for x in (spot, perp):
        x.loc[x["ts"] >= D0 + 12 * 3600, ["open", "high", "low", "close"]] = 120.0
    d, b = sim(spot, perp, funding(0.0), 0.0)
    q = 0.75 / 100
    assert b.resets == [D0 + DAY]                            # loss 0.15 > 0.125 (half of the 0.25 margin)
    q2 = 0.75 / 120                                          # reopened at the same notional
    assert b.reset_cost == pytest.approx((q + q2) * (120 * 0.0015 + 240 * 0.0002))
    assert b.comp["price"] == pytest.approx(0.0)             # spot gain = perp loss
    assert d["pnl"].iloc[1] == pytest.approx(-b.reset_cost)


def test_weekly_stats_and_excess_by_hand():
    m = load("funding_carry")
    idx = pd.date_range("2024-01-01", periods=14).date        # two ISO weeks, Mon-Sun
    x = pd.Series([0.001] * 7 + [-0.0005] * 7, index=idx)
    w = m.weekly(x)
    assert w["weeks"] == 2 and w["ann"] == pytest.approx((0.007 - 0.0035) / 2 * 365.25 / 7)
    se = np.std([0.007, -0.0035], ddof=1) / np.sqrt(2)
    assert w["t"] == pytest.approx(0.00175 / se)
    assert w["max_dd"] == pytest.approx(-0.0035)
    d = pd.DataFrame({"date": idx[:2], "pnl": [0.001, 0.0], "in_s": [DAY, DAY / 2]})
    tb = pd.Series([3.65 / 100 / 365] * 2, index=idx[:2])
    assert m.excess(d, tb).tolist() == pytest.approx([0.001 - 0.0001, -0.00005])


def test_stress_exit_at_the_worst_prices():
    m = load("funding_carry")
    t0 = int(pd.Timestamp("2024-08-05").timestamp())
    spot, perp = bars(1, start=t0), bars(1, start=t0)
    k = perp.index[perp["ts"] == t0 + 3600][0]
    perp.loc[k, "close"] = 90.0                               # the window's biggest 1m move starts the outage
    spot.loc[k + 10, "low"] = 85.0
    perp.loc[k + 20, "high"] = 102.0
    r = [x for x in m.stress("BTCUSDT", m.Bars.of(spot), m.Bars.of(perp)) if x["window"] == "2024-08-05"][0]
    q = 0.75 / 100
    assert r["outage_start"] == pd.Timestamp(t0 + 3600, unit="s")
    assert r["loss"] == pytest.approx(q * (85 - 100) - q * (102 - 100) - q * (85 * 0.0012 + 102 * 0.0007))


def test_cross_venue_shorts_the_higher_funding_venue():
    m = load("funding_carry")
    fb = funding(0.0, days=3)
    ts = np.arange(D0, D0 + 3 * DAY, 3600)
    fh = pd.DataFrame({"coin": "BTC", "ts": ts + 7, "rate": 0.00002, "premium": 0.0})   # 17.5% a year
    d = m.cross_venue("BTCUSDT", fb, fh, D0 + 3 * DAY - 60)
    n = 1.5
    # Binance's first trailing mean exists at its 08:00 settlement: enters at 08:00, collects 09:00-23:00 (15 hours)
    first = d.set_index("date")["pnl"]
    assert first.iloc[0] == pytest.approx(-n * (0.0005 + 0.00045 + 0.0004) + n * 0.00002 * 15)
    assert first.iloc[1] == pytest.approx(n * 0.00002 * 24)
