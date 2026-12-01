"""Fetch data for the Kalshi daily-high-temperature backtest (research/kalshi_weather.py).

    .venv/bin/python research/kalshi_weather_fetch.py /var/tmp/kalshi_weather [--start 2026-08-01 --end 2026-11-29]

All free and public: no key.
- Kalshi markets of the 20 US daily-high series (median > 9k contracts a day; the thinner EWR / TTN / SAN / SDF series
  are left out) whose day falls in [start, end]. Settled before the historical cutoff (Oct 1 2026) they come from
  `/historical/markets`, later ones from `/markets?status=settled`. `expiration_value` is the official high (the
  Weather Company's value for the station in each market's rules), so no separate climate-report download is needed.
- Hourly candlesticks for every market (`/markets/candlesticks`, one event's tickers a call): best yes bid / ask
  at the close of each hour, volume.
- Open-Meteo Single Runs API at each settlement station: the 00z run of every date, gfs_seamless and
  ecmwf_ifs025, hourly temperature_2m for 3 days (runs.parquet; the backtest's forecasts).
- Open-Meteo Previous Runs API at each settlement station: hourly temperature_2m_previous_day1 / _day2 from
  gfs_seamless and ecmwf_ifs025 (the value predicted 24 / 48 hours before the valid hour).

Writes markets.parquet, candles.parquet, runs.parquet, forecasts.parquet, plus failures.json (must be empty before analysing:
a partial download whose gaps correlate with anything is not analysed). Resumable: candles are saved per series.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import requests

KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
OPEN_METEO = "https://previous-runs-api.open-meteo.com/v1/forecast"

# series -> (city, station ICAO, lat, lon, IANA tz). Station from each series' rules_primary (CLIxxx), Nov 30 2026.
CITIES = {
    "KXHIGHNY": ("New York", "KNYC", 40.7790, -73.9692, "America/New_York"),
    "KXHIGHCHI": ("Chicago", "KMDW", 41.7860, -87.7524, "America/Chicago"),
    "KXHIGHMIA": ("Miami", "KMIA", 25.7881, -80.3169, "America/New_York"),
    "KXHIGHAUS": ("Austin", "KAUS", 30.1831, -97.6799, "America/Chicago"),
    "KXHIGHLAX": ("Los Angeles", "KLAX", 33.9382, -118.3866, "America/Los_Angeles"),
    "KXHIGHDEN": ("Denver", "KDEN", 39.8466, -104.6562, "America/Denver"),
    "KXHIGHPHIL": ("Philadelphia", "KPHL", 39.8733, -75.2268, "America/New_York"),
    "KXHIGHTSEA": ("Seattle", "KSEA", 47.4447, -122.3144, "America/Los_Angeles"),
    "KXHIGHTDC": ("Washington DC", "KDCA", 38.8483, -77.0342, "America/New_York"),
    "KXHIGHTPHX": ("Phoenix", "KPHX", 33.4278, -112.0037, "America/Phoenix"),
    "KXHIGHTSFO": ("San Francisco", "KSFO", 37.6197, -122.3647, "America/Los_Angeles"),
    "KXHIGHTATL": ("Atlanta", "KATL", 33.6301, -84.4418, "America/New_York"),
    "KXHIGHTDAL": ("Dallas", "KDFW", 32.8974, -97.0220, "America/Chicago"),
    "KXHIGHTBOS": ("Boston", "KBOS", 42.3606, -71.0097, "America/New_York"),
    "KXHIGHTMIN": ("Minneapolis", "KMSP", 44.8831, -93.2289, "America/Chicago"),
    "KXHIGHTLV": ("Las Vegas", "KLAS", 36.0719, -115.1634, "America/Los_Angeles"),
    "KXHIGHTNOLA": ("New Orleans", "KMSY", 29.9934, -90.2580, "America/Chicago"),
    "KXHIGHTOKC": ("Oklahoma City", "KOKC", 35.3889, -97.6007, "America/Chicago"),
    "KXHIGHTSATX": ("San Antonio", "KSAT", 29.5443, -98.4839, "America/Chicago"),
    "KXHIGHTHOU": ("Houston", "KHOU", 29.6375, -95.2825, "America/Chicago"),
}
MODELS = ("gfs_seamless", "ecmwf_ifs025")

S = requests.Session()
S.headers["User-Agent"] = "research-client"


def get(url: str, params: dict, tries: int = 6) -> dict:
    for i in range(tries):
        try:
            r = S.get(url, params=params, timeout=30)
        except requests.RequestException:
            time.sleep(2 * (i + 1))
            continue
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(float(r.headers.get("Retry-After", 2 * (i + 1))))
            continue
        r.raise_for_status()
        time.sleep(0.12)
        return r.json()
    raise RuntimeError(f"failed after {tries} tries: {url} {params}")


def ts(s: str | None) -> float | None:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() if s else None


def event_day(event_ticker: str) -> date | None:
    try:
        return datetime.strptime(event_ticker.split("-")[1], "%y%b%d").date()  # 26NOV20
    except (IndexError, ValueError):
        return None  # other ticker formats (none fall in the window)


def num(v) -> float | None:
    """expiration_value is usually "68.00"; some markets carry a bracket label ("70° to 71°") instead."""
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fetch_markets(series: str, start: date, end: date) -> list[dict]:
    rows: dict[str, dict] = {}
    for path, extra in (("/historical/markets", {}), ("/markets", {"status": "settled"})):
        cursor = None
        while True:
            params = {"series_ticker": series, "limit": 1000, **extra}
            if cursor:
                params["cursor"] = cursor
            d = get(KALSHI + path, params)
            ms = d.get("markets", [])
            for m in ms:
                day = event_day(m["event_ticker"])
                if day and start <= day <= end:
                    rows[m["ticker"]] = m
            cursor = d.get("cursor")
            if not cursor or not ms:  # page everything: listing order isn't relied on
                break
    out = []
    for m in rows.values():
        out.append({
            "ticker": m["ticker"], "event": m["event_ticker"], "series": series,
            "day": event_day(m["event_ticker"]).isoformat(),
            "strike_type": m.get("strike_type"), "floor": m.get("floor_strike"), "cap": m.get("cap_strike"),
            "result": m.get("result"),
            "high": num(m.get("expiration_value")),
            "expiration_raw": str(m.get("expiration_value")),
            "volume": float(m.get("volume_fp") or m.get("volume") or 0),
            "open_ts": ts(m.get("open_time")), "close_ts": ts(m.get("close_time")),
            "rules": m.get("rules_primary", "")[:300],
        })
    return out


def fetch_candles(mk: pd.DataFrame, outdir: Path, failures: list) -> None:
    cdir = outdir / "candles"
    cdir.mkdir(exist_ok=True)
    for series, g in mk.groupby("series"):
        f = cdir / f"{series}.parquet"
        if f.exists():
            continue
        rows = []
        for ev, e in g.groupby("event"):
            tick = ",".join(e.ticker)
            st, en = int(e.open_ts.min()), int(e.close_ts.max()) + 3600
            try:
                d = get(KALSHI + "/markets/candlesticks",
                        {"market_tickers": tick, "start_ts": st, "end_ts": en, "period_interval": 60})
            except Exception as exc:  # noqa: BLE001
                failures.append({"event": ev, "error": str(exc)})
                continue
            mkts = [m for m in d.get("markets", []) if m.get("candlesticks")]
            # the batch endpoint returns nothing for older markets: fetch those one at a time
            for t in sorted(set(e.ticker) - {m["market_ticker"] for m in mkts}):
                c = None
                for path in (f"/series/{series}/markets/{t}/candlesticks", f"/historical/markets/{t}/candlesticks"):
                    try:
                        c = get(KALSHI + path, {"start_ts": st, "end_ts": en, "period_interval": 60})["candlesticks"]
                    except Exception:  # noqa: BLE001
                        c = None
                    if c:
                        break
                if c:
                    mkts.append({"market_ticker": t, "candlesticks": c})
                else:
                    failures.append({"ticker": t, "error": "no candles returned"})
            for m in mkts:
                for c in m["candlesticks"]:
                    def p(block, key):
                        b = c.get(block) or {}
                        v = b.get(key + "_dollars", b.get(key))
                        return float(v) if v not in (None, "") else None
                    rows.append({
                        "ticker": m["market_ticker"], "ts": c["end_period_ts"],
                        "ask": p("yes_ask", "close"), "bid": p("yes_bid", "close"),
                        "last": p("price", "close"),
                        "volume": float(c.get("volume_fp") or c.get("volume") or 0),
                    })
        pd.DataFrame(rows).to_parquet(f, index=False)
        print(f"  candles {series}: {len(rows)} rows", flush=True)


def fetch_forecasts(start: date, end: date) -> pd.DataFrame:
    frames = []
    hourly = [f"temperature_2m_previous_day{n}" for n in (1, 2)]
    for series, (city, icao, lat, lon, tz) in CITIES.items():
        d = get(OPEN_METEO, {
            "latitude": lat, "longitude": lon, "hourly": ",".join(hourly), "models": ",".join(MODELS),
            "start_date": (pd.Timestamp(start) - pd.Timedelta(days=2)).date().isoformat(),
            "end_date": (pd.Timestamp(end) + pd.Timedelta(days=2)).date().isoformat(),
            "temperature_unit": "fahrenheit", "timezone": "GMT",
        })
        h = d["hourly"]
        df = pd.DataFrame({"time_utc": pd.to_datetime(h["time"], utc=True)})
        for k, v in h.items():
            if k != "time":
                df[k.replace("temperature_2m_previous_", "")] = v
        df["series"] = series
        frames.append(df)
        time.sleep(1.0)
    return pd.concat(frames, ignore_index=True)


SINGLE_RUNS = "https://single-runs-api.open-meteo.com/v1/forecast"


def fetch_runs(start: date, end: date, outdir: Path, failures: list) -> pd.DataFrame:
    """The 00z run of every date from start-1 to end, both models, 3 days of hourly temperature.

    The 00z run of date X is what the backtest uses at X 10:00 local (for day X) and X 14:00 local (for day X+1):
    GFS publishes it by ~04:30 UTC and ECMWF open data by ~08 UTC, before either decision time in every city.
    """
    rdir = outdir / "runs"
    rdir.mkdir(exist_ok=True)
    for series, (city, icao, lat, lon, tz) in CITIES.items():
        f = rdir / f"{series}.parquet"
        if f.exists():
            continue
        frames = []
        for run in pd.date_range(pd.Timestamp(start) - pd.Timedelta(days=1), pd.Timestamp(end), freq="D"):
            try:
                d = get(SINGLE_RUNS, {
                    "latitude": lat, "longitude": lon, "hourly": "temperature_2m", "models": ",".join(MODELS),
                    "run": run.strftime("%Y-%m-%dT00:00"), "forecast_days": 3,
                    "temperature_unit": "fahrenheit", "timezone": "GMT",
                })
            except Exception as exc:  # noqa: BLE001
                failures.append({"series": series, "run": str(run), "error": str(exc)})
                continue
            h = d["hourly"]
            df = pd.DataFrame({"time_utc": pd.to_datetime(h["time"], utc=True)})
            for m in MODELS:
                df[m] = h.get(f"temperature_2m_{m}")
            df["run"] = run.tz_localize("UTC")
            df["series"] = series
            frames.append(df)
            time.sleep(0.25)
        pd.concat(frames, ignore_index=True).to_parquet(f, index=False)
        print(f"  runs {series}: {len(frames)}", flush=True)
    return pd.concat([pd.read_parquet(p) for p in sorted(rdir.glob("*.parquet"))], ignore_index=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir")
    ap.add_argument("--start", default="2026-08-01")
    ap.add_argument("--end", default="2026-11-29")
    a = ap.parse_args()
    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    start, end = date.fromisoformat(a.start), date.fromisoformat(a.end)
    failures: list = []

    mf = out / "markets.parquet"
    if mf.exists():
        mk = pd.read_parquet(mf)
    else:
        rows = []
        for s in CITIES:
            r = fetch_markets(s, start, end)
            print(f"  markets {s}: {len(r)} on {len({x['event'] for x in r})} days", flush=True)
            rows += r
        mk = pd.DataFrame(rows)
        mk.to_parquet(mf, index=False)
    fetch_candles(mk, out, failures)
    ff = out / "forecasts.parquet"
    if not ff.exists():
        fetch_forecasts(start, end).to_parquet(ff, index=False)
    fetch_runs(start, end, out, failures).to_parquet(out / "runs.parquet", index=False)
    cd = pd.concat([pd.read_parquet(p) for p in sorted((out / "candles").glob("*.parquet"))], ignore_index=True)
    cd.to_parquet(out / "candles.parquet", index=False)
    (out / "failures.json").write_text(json.dumps(failures, indent=1))
    print(f"markets {len(mk)}, candles {len(cd)}, failures {len(failures)}", flush=True)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
