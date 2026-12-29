"""Every settled tennis match-winner market on Kalshi (public API): results.py OUT -> results.parquet (event, player, won, close time). Used for player ratings."""
import sys
import time
from pathlib import Path

import pandas as pd
import requests

B, S = "https://api.elections.kalshi.com/trade-api/v2", requests.Session()


def pages(path, **p):
    c = None
    while True:
        for i in range(8):
            r = S.get(B + path, params=p | ({"cursor": c} if c else {}), timeout=20)
            if r.status_code != 429 and r.status_code < 500:
                break
            time.sleep(1.5 * (i + 1))
        r.raise_for_status()
        j = r.json()
        yield from j["markets"]
        c = j.get("cursor")
        time.sleep(.15)
        if not c or not j["markets"]:
            return


rows, t0 = [], time.time()
for s in ("KXITFMATCH", "KXITFWMATCH", "KXATPCHALLENGERMATCH", "KXWTACHALLENGERMATCH", "KXATPMATCH", "KXWTAMATCH", "KXCHALLENGERMATCH"):
    for path, p in (("/historical/markets", {}), ("/markets", dict(status="settled"))):
        n = len(rows)
        for m in pages(path, series_ticker=s, limit=1000, **p):
            rows.append((s, m["event_ticker"], m["ticker"], m.get("yes_sub_title"), m.get("result"), m.get("close_time"), m.get("occurrence_datetime"), float(m.get("volume_fp") or m.get("volume") or 0)))
        print(s, path, len(rows) - n, f"{time.time() - t0:.0f}s", flush=True)
d = pd.DataFrame(rows, columns=["series", "event", "ticker", "player", "result", "close", "occ", "volume"]).drop_duplicates("ticker")
d.to_parquet(Path(sys.argv[1]) / "results.parquet")
print("done:", d.event.nunique(), "matches,", d.player.nunique(), "names", d.close.min(), d.close.max())
