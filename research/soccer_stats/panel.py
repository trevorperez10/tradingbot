"""What had happened on the pitch by each 5-minute snapshot, next to Kalshi's quotes.

    arch -x86_64 .venv/bin/python research/soccer_stats/panel.py OUT explore       # OUT/panel_<part>.parquet: one row per match and snapshot

Events carry the match clock, quotes real time. Real start of each half: a match's own goals (clock of the goal against the minute the totals prices jumped) or, for the second half, the feed's last stamped event;
otherwise the usual delay. An event counts only `LATE` minutes after that estimate, so a wrong start of up to LATE minutes can't leak the future."""
import json
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

R = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(R / "soccer_deep")]

LATE = 2.0
SHOT = dict(shot_on_target=1.0, shot_off_target=.3, shot_blocked=.25, score_change=1.0, penalty_missed=1.0, possible_goal=0.0)
KIND = dict(corner_kick="corner", yellow_card="yellow", red_card="red", yellow_red_card="red", foul="foul", substitution="sub", substitution_in="sub", offside="offside", injury_time_shown="board")


def clock(e):
    """minutes into the match; stoppage of the first half stays 45 + x in half 1"""
    m = re.match(r"^(\d+)(?::(\d+))?(?:\+(\d+))?$", str(e.get("clock") or ""))
    return int(m[1]) + int(m[2] or 0) / 60 + int(m[3] or 0) if m else None


def read(f):
    """list of (half, clock, kind, side +1 home / -1 away / 0, weight, text)"""
    x = json.loads(Path(f).read_text())
    out = []
    for p in (x["pbp"] or {}).get("periods", []):
        h = p.get("period_number")
        for e in p["events"]:
            c, t = clock(e), e["event_type"]
            if c is None or h not in (1, 2):
                continue
            s = dict(home=1, away=-1).get(e.get("competitor"), 0)
            if t == "score_change":
                out.append((h, c, "goal", s, 1.0, ""))
            if t in SHOT:
                out.append((h, c, "shot", s, SHOT[t], ""))
            elif t in KIND:
                out.append((h, c, KIND[t], s, 1.0, e.get("description") or ""))
    lp = (x["live"] or {}).get("last_play") or {}
    m = re.search(r"\((\d+)(?:\+(\d+))?'\)", lp.get("description") or "")
    stamp = (lp["occurence_ts"], int(m[1]) + int(m[2] or 0) - .5) if m and lp.get("occurence_ts") and int(m[1]) > 45 else None
    return sorted(out, key=lambda z: (z[0], z[1])), stamp, any(z[2] == "shot" for z in out) and sum(z[2] == "shot" and z[4] < 1 for z in out) >= 3


def starts(ev, stamp, ko, jumps, usual=(2.0, 64.0)):
    """minutes after the listed kick-off when each half began. jumps: minutes (after ko) at which prices showed a goal."""
    s = list(usual)
    if stamp:
        z = (stamp[0] - ko) / 60 - (stamp[1] - 45)
        if 55 < z < 90:
            s[1] = z
    for h in (1, 2):
        if h == 2 and stamp and s[1] != usual[1]:
            continue
        d = [j - (c - 45 * (h - 1)) - s[h - 1] for hh, c, k, *_ in ev if hh == h and k == "goal" for j in jumps]
        d = [x for x in d if -4 <= x <= 12]
        if d:
            s[h - 1] += min(d, key=abs)
    return s


def one(a):
    match, f, ko, mins, jumps = a
    ev, stamp, shots = read(f)
    if not ev:
        return []
    s1, s2 = starts(ev, stamp, ko, jumps)
    t = np.array([(s1 + c if h == 1 else s2 + c - 45) for h, c, *_ in ev]) + LATE
    k, side, w = (np.array([e[i] for e in ev]) for i in (2, 3, 4))
    first_end = s1 + max([c for h, c, *_ in ev if h == 1] + [45])
    rows = []
    for m in mins:
        r = dict(match=match, minute=m, shots_known=shots, s1=s1, s2=s2, stamp=stamp is not None, clock=m - s1 if m < s2 else m - s2 + 45, half=1 if m < first_end else 1.5 if m < s2 else 2)
        for n in ("goal", "shot", "corner", "yellow", "red", "foul", "sub"):
            for lab, g in (("", t <= m), ("_15", (t <= m) & (t > m - 15))):
                u = g & (k == n)
                r[f"{n}_h{lab}"], r[f"{n}_a{lab}"] = w[u & (side > 0)].astype(float).sum(), w[u & (side < 0)].astype(float).sum()
        b = [e for e, q in zip(ev, t) if e[2] == "board" and q <= m]
        g = re.search(r"\d+", b[-1][5]) if b else None
        r["board"] = float(g[0]) if g and b[-1][0] == (1 if m < s2 else 2) else np.nan
        rows.append(r)
    return rows


def jumps_of(q):
    """minutes at which the score read from prices went up (soccer_deep/build.py), 5-minute snapshots are too coarse, so this uses the 1-minute quotes via build.score."""
    from build import grid, score
    f, g = q
    c = pd.read_parquet(f).sort_values(["ticker", "t"])
    c = {k: x[["t", "bid", "ask"]].to_numpy(float) for k, x in c.groupby("ticker")}
    ko, end = g["ko"].iloc[0], g["end"].iloc[0]
    M = np.arange(0, int((end - ko) // 60) + 1)
    ov = g[(g["kind"] == "TOTAL") & g["strike"].notna()].sort_values("strike")
    b, a = grid(c, ov["ticker"].tolist(), ko + 60 * M)
    goals, _ = score(b, a, np.zeros((2, len(M))), len(M))
    d = np.diff(goals)
    return g["match"].iloc[0], [int(i) + 1 for i in np.nonzero(d > 0)[0]]


def main(out, part, deep=Path("/var/tmp/soccer2")):
    from build import PART
    from fetch import table
    d = table(deep)
    a, z = PART[part]
    d = d[(d["ko"] >= a) & (d["ko"] < z) & d["kind"].isin(["TOTAL", "GAME"])]
    L = [(deep / "c" / f"{m}.parquet", g) for m, g in d.groupby("match") if (deep / "c" / f"{m}.parquet").exists() and (out / "ev" / f"{m}.json").exists()]
    with ProcessPoolExecutor(8) as ex:
        J = dict(ex.map(jumps_of, L, chunksize=8))
    jobs = [(g["match"].iloc[0], out / "ev" / f"{g['match'].iloc[0]}.json", g["ko"].iloc[0], list(range(5, int((g["end"].iloc[0] - g["ko"].iloc[0]) // 60) - 1, 5)), J[g["match"].iloc[0]]) for _, g in L]
    r = pd.DataFrame([x for j in jobs for x in one(j)])
    r.to_parquet(out / f"panel_{part}.parquet")
    q = r.drop_duplicates("match")
    print(f"{len(L)} matches, {len(q)} with events, {q.shots_known.sum()} with every shot; half starts (minutes after listed kick-off): first {np.percentile(q.s1, [5, 25, 50, 75, 95]).round(1)}, second {np.percentile(q.s2, [5, 25, 50, 75, 95]).round(1)}; "
          f"stamped second half {np.percentile(q[q.stamp].s2, [5, 25, 50, 75, 95]).round(1) if q.stamp.any() else ''}")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
