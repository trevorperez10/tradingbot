"""Does Polymarket US's public trade feed leave out trades between two directly connected members ("pro" on both sides)?

    arch -x86_64 .venv/bin/python research/alpha_discovery/hidden.py            # reads /var/tmp/alpha/es_trades.csv.gz

Test 1, exact. Trade ids are base-32 numbers from a counter. Within one taker order the counter goes up by 3 per fill, so a step of 6 is one fill the feed never showed.
If only pro-pro fills are left out, orders by ordinary takers must have no missing steps and orders by pro takers must have some, between and beside their visible fills."""
import numpy as np
import pandas as pd

ABC = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def count(s: str) -> int:
    """The counter inside a trade id: its high part times 4 plus its two lowest bits."""
    v = 0
    for ch in s:
        v = v * 32 + ABC.index(ch)
    return (v >> 16) * 4 + (v & 3)


def steps(t: pd.DataFrame) -> pd.DataFrame:
    """One row per pair of neighbouring visible fills of one taker order."""
    t = t.assign(c=[count(s) for s in t["id"]], pro=t["taker_intent"].eq("ORDER_INTENT_UNDEFINED"))
    t = t.sort_values(["slug", "ex_ts", "taker_side", "pro", "c"])
    k = ["slug", "ex_ts", "taker_side", "pro"]
    t["step"], t["n"] = t.groupby(k)["c"].diff(), t.groupby(k)["c"].transform("size")
    return t


if __name__ == "__main__":
    t = steps(pd.read_csv("/var/tmp/alpha/es_trades.csv.gz"))
    s = t[t["step"].notna()]
    for pro, x in s.groupby("pro"):
        same = x[x["step"] <= 3 * 60]
        print("PRO TAKER " if pro else "RETAIL/API", f"neighbouring fills {len(x):,}; step 3: {(x['step'] == 3).mean():.2%}; a multiple of 3 above 3: {((x['step'] > 3) & (x['step'] % 3 == 0)).mean():.2%}; other: {((x['step'] % 3 != 0)).mean():.2%}",
              f"| missing fills per visible fill {((same['step'] / 3 - 1).clip(lower=0)).sum() / len(same):.3f}", x["step"].value_counts().head(8).to_dict())
    f = t.groupby(["slug", "ex_ts", "taker_side", "pro"]).agg(first=("id", "first"), n=("id", "size")).reset_index()
    f["lead"] = [int(count(x) % (4 * 16)) for x in f["first"]]
    print("position of the first visible fill in its block (share):")
    print(f.groupby("pro")["lead"].value_counts(normalize=True).unstack(0).fillna(0).sort_index().head(24).round(3).T.to_string())
