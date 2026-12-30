"""Who earns from whom: cents a contract kept by the resting order, by the class of trader on each side. DEV events only unless `hold` is given.

    arch -x86_64 .venv/bin/python research/alpha_discovery/who.py esports|sports [hold]"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import load, show, table  # noqa: E402

pd.set_option("display.width", 250)
kind, part = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "dev"
d = load(kind, part)
print(kind, part, f"{len(d):,} trades, {d['ev'].nunique()} events, {d['qty'].sum():,.0f} contracts; cents a contract kept by the maker (t): US mid after 5s / 5 min, leader after 5s / 5 min, result")
show("ALL", table(d, d["open"].rename("open")))
show("maker class x taker class", table(d, ["mc", "tc"]))
show("the same, at most 10 contracts a print", table(d, ["mc", "tc"], cap=10))
d["size"] = pd.cut(d["order"], [0, 1, 10, 100, 1000, 1e9], labels=["<=1", "1-10", "10-100", "100-1k", ">1k"])
show("taker class x order size", table(d, ["tc", "size"]))
d["maker_px"] = pd.cut(d["px"], [0, .05, .15, .35, .65, .85, .95, 1], labels=["0-5c", "5-15", "15-35", "35-65", "65-85", "85-95", "95+"])
show("price the maker paid", table(d, ["maker_px"]))
show("price x taker class", table(d, ["maker_px", "tc"]))
show("group x taker class", table(d, ["grp", "tc"]))
