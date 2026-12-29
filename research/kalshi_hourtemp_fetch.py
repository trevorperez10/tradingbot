"""Data for the Kalshi hourly-temperature lag test (free, public).

    python research/kalshi_hourtemp_fetch.py OUT asos      # 1-minute airport temperatures (Iowa Environmental Mesonet archive)
    python research/kalshi_hourtemp_fetch.py OUT markets   # settled Kalshi hourly markets with the official index value
    python research/kalshi_hourtemp_fetch.py OUT trades    # every public trade on those markets (resumable, one file an event)
"""
import io, sys, time, json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pandas as pd, requests

B = "https://api.elections.kalshi.com/trade-api/v2"
CITIES = {"NYC": ("KXTEMPNYCHS", "LGA EWR TEB CDW HPN FRG SMQ ISP"), "MIA": ("KXTEMPMIAH", "MIA OPF FLL FXE PMP"),
          "CHI": ("KXTEMPCHIHS", "MDW ORD PWK DPA ARR"), "LAX": ("KXTEMPLAXHS", "HHR LAX SMO LGB SNA")}
S = requests.Session()


def get(url, **q):
    for k in range(9):
        try:
            r = S.get(url, params=q, timeout=120)
        except requests.RequestException:
            time.sleep(3 + 3 * k); continue
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(2 + 3 * k); continue
        r.raise_for_status()
        return r
    raise RuntimeError(f"gave up on {url} {q}")


def asos(O):
    for city, (_, st) in CITIES.items():
        for s in st.split():
            for a in pd.date_range("2026-04-01" if city == "MIA" else "2026-09-01", "2026-12-01", freq="MS"):
                f = O / "asos" / f"{city}_{s}_{a:%Y%m}.parquet"
                if f.exists() and a < pd.Timestamp("2026-12-01"):
                    continue
                b = a + pd.offsets.MonthBegin(1)
                t = get("https://mesonet.agron.iastate.edu/cgi-bin/request/asos1min.py", station=s, vars="tmpf", sts=f"{a:%Y-%m-%dT%H:%MZ}",
                        ets=f"{b:%Y-%m-%dT%H:%MZ}", sample="1min", what="download", tz="UTC", delim="comma").text
                d = pd.read_csv(io.StringIO(t), na_values=["M", ""])
                d = pd.DataFrame({"t": pd.to_datetime(d["valid(UTC)"]), "f": pd.to_numeric(d["tmpf"], errors="coerce")}).dropna()
                d.to_parquet(f); print(city, s, f"{a:%Y-%m}", len(d), f"{len(d) / ((b - a).days * 1440):.0%}", flush=True); time.sleep(1)


def markets(O):
    rows = {}
    for city, (ser, _) in CITIES.items():
        for p, q in (("/historical/markets", {}), ("/markets", {"status": "settled"})):
            c = None
            while True:
                d = get(B + p, series_ticker=ser, limit=1000, **q, **({"cursor": c} if c else {})).json()
                for m in d["markets"]:
                    rows[m["ticker"]] = dict(city=city, ticker=m["ticker"], event=m["event_ticker"], close=m["close_time"], open=m["open_time"], strike=m.get("floor_strike"),
                                             result=m["result"], value=pd.to_numeric(m.get("expiration_value"), errors="coerce"), vol=float(m.get("volume_fp") or 0),
                                             hist=p.startswith("/hist"), settled=m.get("settlement_ts"), rules=m["rules_primary"][:200])
                c = d.get("cursor")
                if not c: break
                time.sleep(.3)
    d = pd.DataFrame(rows.values()); d.to_parquet(O / "markets.parquet"); print(d.groupby("city").agg(n=("ticker", "size"), events=("event", "nunique"), vol=("vol", "sum")), d.result.value_counts())


def trades(O):
    m = pd.read_parquet(O / "markets.parquet"); (O / "trades").mkdir(exist_ok=True)
    m = m[m.vol > 0]
    def one(e, g):
        f = O / "trades" / f"{e}.parquet"
        if f.exists(): return 0
        out = []
        for r in g.itertuples():
            c = None
            while True:
                d = get(B + ("/historical/trades" if r.hist else "/markets/trades"), ticker=r.ticker, limit=1000, **({"cursor": c} if c else {})).json()
                out += [(r.ticker, t["created_time"], float(t["yes_price_dollars"]), float(t["count_fp"]), t["taker_side"]) for t in d["trades"]]
                c = d.get("cursor")
                if not c: break
        pd.DataFrame(out, columns=["ticker", "ts", "yes", "n", "side"]).to_parquet(f); return len(out)
    with ThreadPoolExecutor(int(sys.argv[3]) if len(sys.argv) > 3 else 3) as ex:
        fs = [ex.submit(one, e, g) for e, g in m.groupby("event")]
        n = bad = 0
        for i, x in enumerate(fs):
            try: n += x.result()
            except Exception as err: bad += 1; print("failed", err, flush=True)
            if i % 200 == 0: print(i, len(fs), n, bad, flush=True)
    print("done", len(fs), "events", n, "trades", bad, "failed")


def candles(O):
    """One-minute best bid / ask closes for every market in the hour (batched for recent markets, one by one for historical)."""
    m = pd.read_parquet(O / "markets.parquet"); m = m[m.rules.str.contains("Synoptic")]
    m["c"] = pd.to_datetime(m.close, utc=True, format="ISO8601").astype("datetime64[s, UTC]").astype("int64")
    m = m[(m.c >= 1788998400)]                                            # Sep 10 2026 on
    (O / "candles").mkdir(exist_ok=True)
    num = lambda x: float(x) if x is not None else float("nan")
    def rows(t, cs):
        out = []
        for k in cs:
            b, a = k.get("yes_bid") or {}, k.get("yes_ask") or {}
            out.append((t, k["end_period_ts"], num(b.get("close_dollars", b.get("close"))), num(a.get("close_dollars", a.get("close"))), num(k.get("volume_fp", k.get("volume")) or 0)))
        return out
    def one(c, g):
        f = O / "candles" / f"{c}.parquet"
        if f.exists(): return 0
        out = []; rec = g[~g["hist"]]; old = g[g["hist"] & (g.vol > 0)]
        for i in range(0, len(rec), 80):
            d = get(B + "/markets/candlesticks", market_tickers=",".join(rec.ticker.iloc[i:i + 80]), start_ts=int(c) - 3600, end_ts=int(c), period_interval=1).json()
            for x in d["markets"]: out += rows(x["market_ticker"], x["candlesticks"])
        for t in old.ticker:
            out += rows(t, get(B + f"/historical/markets/{t}/candlesticks", start_ts=int(c) - 3600, end_ts=int(c), period_interval=1).json()["candlesticks"])
        pd.DataFrame(out, columns=["ticker", "ts", "bid", "ask", "vol"]).to_parquet(f); return len(out)
    gs = sorted(m.groupby("c"), key=lambda x: -x[0]); n = bad = 0
    with ThreadPoolExecutor(int(sys.argv[3]) if len(sys.argv) > 3 else 3) as ex:
        for i, x in enumerate([ex.submit(one, c, g) for c, g in gs]):
            try: n += x.result()
            except Exception as err: bad += 1; print("failed", repr(err)[:200], flush=True)
            if i % 100 == 0: print(i, len(gs), n, bad, flush=True)
    print("done", len(gs), "hours", n, "candles", bad, "failed")


if __name__ == "__main__":
    {"asos": asos, "markets": markets, "trades": trades, "candles": candles}[sys.argv[2]](Path(sys.argv[1]))
