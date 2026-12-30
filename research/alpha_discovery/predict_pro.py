"""Can a maker tell, before a fill, whether a pro will be the one to hit the quote? Logistic model on the frozen rule's simulated fills, DEV matches only, 5 folds by match.

    arch -x86_64 .venv/bin/python research/alpha_discovery/predict_pro.py            # DEV, cross-validated
    arch -x86_64 .venv/bin/python research/alpha_discovery/predict_pro.py hold       # the one check below

RULE (fixed Dec 29 2026, after P1-P3 of confirm.py were read on the same HOLD fills and before this model was scored on them: a third cut of those fills, not a clean one.)
 P4 Fit once on every DEV fill, exactly the features and penalty below. HOLD fills are split at the DEV median score. SUPPORTED if AUC >= 0.65 and the low-risk half keeps more
    than the high-risk half 30 minutes later (t >= 2, errors by match), with the same sign at 5 minutes and at the result. A pass earns a forward test, not a change to any bot.
END RULE"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import cl  # noqa: E402
from our_fills import joined  # noqa: E402


def design(j):
    lg = lambda c, f: np.log10(j[c].fillna(f).clip(1e-2, 1e5))
    X = pd.DataFrame(dict(since_pro=lg("since_pro", 1e4), since_ret=lg("since_ret", 1e4), depth=lg("depth", 1e3), dimb=j["dimb"].fillna(.5), share=j["pro_share_sofar"].fillna(.3), lead_spread=j["lead_spread"].fillna(1).clip(0, 10),
                          discount=100 * (j["mid"] - j["price"]), g_age=lg("g_age", 1), vol=lg("vol5m", 1), rng=j["range5m"].fillna(0), before5=100 * j["before5"].fillna(0), us_spread=100 * (j["us_ask"] - j["us_bid"]).fillna(.1),
                          alone=(j["rank"] == "best alone").astype(float), behind=(j["rank"] == "behind the best").astype(float), mins=j["mins"].clip(0, 300) / 60, off=(j["price"] - .5).abs()))
    return X


def fit(X, y, l2=5.0):
    X = np.c_[np.ones(len(X)), X]
    w = np.zeros(X.shape[1])
    for _ in range(25):
        p = 1 / (1 + np.exp(-X @ w))
        H = (X * (p * (1 - p))[:, None]).T @ X + l2 * np.eye(X.shape[1])
        w -= np.linalg.solve(H, X.T @ (p - y) + l2 * w * np.r_[0, np.ones(len(w) - 1)])
    return w


def auc(s, y):
    r = pd.Series(s).rank().to_numpy()
    n = y.sum()
    return (r[y == 1].sum() - n * (n + 1) / 2) / (n * (len(y) - n))


def check():
    from confirm import diff
    a, b = (x[x["tc"].notna()].reset_index(drop=True) for x in (joined("dev"), joined("hold")))
    X, H = design(a), design(b)
    m, sd = X.mean(), X.std() + 1e-9
    w = fit(((X - m) / sd).to_numpy(), (a["tc"] == "pro").to_numpy(float))
    sc = lambda Z: np.c_[np.ones(len(Z)), ((Z - m) / sd).to_numpy()] @ w
    s, cut = sc(H), np.median(sc(X))
    u, low = auc(s, (b["tc"] == "pro").to_numpy(float)), pd.Series(s < cut)
    r = {c: diff(b, low, c) for c in ("v300", "v1800", "res")}
    print(f"P4 HOLD: AUC {u:.3f}; low-risk half {b.loc[low, 'contracts'].sum() / b['contracts'].sum():.0%} of contracts, pro share {(b.loc[low, 'tc'] == 'pro').mean():.0%} vs {(b.loc[~low, 'tc'] == 'pro').mean():.0%}",
          {c: f"low {p:+.2f} high {q:+.2f} diff {e:+.2f} (t {t:+.1f})" for c, (p, q, e, t) in r.items()})
    print("P4", "SUPPORTED" if u >= .65 and r["v1800"][3] >= 2 and r["v300"][2] > 0 and r["res"][2] > 0 else "NOT SUPPORTED")


if __name__ == "__main__":
    if "hold" in sys.argv:
        check()
        sys.exit()
    j = joined("dev")
    j = j[j["tc"].notna()].reset_index(drop=True)
    X, y = design(j), (j["tc"] == "pro").to_numpy(float)
    f = pd.factorize(j["cid"])[0]
    f = np.random.default_rng(1).permutation(f.max() + 1)[f] % 5
    s, bad = np.zeros(len(j)), np.zeros(len(j))
    good = 100 * j["v1800"].to_numpy(float)
    for k in range(5):
        a = f != k
        m, sd = X[a].mean(), X[a].std() + 1e-9
        Z = ((X - m) / sd).to_numpy()
        w = fit(Z[a], y[a])
        s[~a] = np.c_[np.ones((~a).sum()), Z[~a]] @ w
        A_ = np.c_[np.ones(a.sum()), Z[a]]                                    # ridge straight on the 30-minute value
        b = np.linalg.solve(A_.T @ A_ + 500 * np.eye(A_.shape[1]), A_.T @ np.clip(good[a], -30, 30))
        bad[~a] = np.c_[np.ones((~a).sum()), Z[~a]] @ b
    print("out-of-fold AUC for `a pro will hit this`:", round(auc(s, y), 3))
    print("weights (standardised, last fold):", dict(zip(["const", *X.columns], w.round(2))))
    for name, sc in (("least likely pro first", -s), ("value model, best first", bad)):
        q = pd.qcut(pd.Series(sc).rank(method="first"), 5, labels=["worst fifth", "2", "3", "4", "best fifth"])
        for b, x in j.groupby(q, observed=True):
            r = [cl(100 * x["contracts"] * x[c], x["contracts"], x["cid"]) for c in ("v300", "v1800", "res")]
            print(f"  {name:26}{b:12} pro {(x['tc'] == 'pro').mean():.0%}  " + "  ".join(f"{a:+.2f} ({a / e:+.1f})" for a, e, _ in r))
