"""How wide is one SD of a weekly score? Fits and grades the page's ± (docs/research/SPREAD_BACKTEST.md).

    PYTHONPATH=src python scripts/research/spread_backtest.py --rows ROWS.parquet

ROWS (parquet or csv) is one line per player-week he played: season, week, position,
actual, baseline (the usage baseline's mean), served (the mean the page serves, out of
sample for that season), and optionally sleeper (used only to deal lineups). It is
built from Sleeper's past projections, so it is not in this repository.

`old` is what the page did until 2026-12-30: baseline mean x the literature's ratio,
floor 1.5, left as it was when a better mean replaced the baseline's. `new` is
max(a + b x served, 1.5) per position, fitted by CRPS with the scored season left out;
the last season is scored with the seasons before it, which is the fit that ships.
Writes nothing.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.stats import norm

OLD = {"QB": 0.42, "RB": 0.55, "WR": 0.58, "TE": 0.65}
FLOOR, MIN_SERVED = 1.5, 3.0
POOL = {"QB": 12, "RB": 30, "WR": 30, "TE": 12}


def crps(y, m, s):
    z = (y - m) / s
    return s * (z * (2 * norm.cdf(z) - 1) + 2 * norm.pdf(z) - 1 / np.sqrt(np.pi))


def fit(df: pd.DataFrame, mean: str = "served") -> np.ndarray:
    """(a, b) of one position's line, on rows projected MIN_SERVED or more."""
    df = df[df[mean] >= MIN_SERVED]
    y, m = df["actual"].to_numpy(), df[mean].to_numpy()
    return minimize(lambda t: crps(y, m, np.maximum(t[0] + t[1] * m, FLOOR)).mean(),
                    [3, .3], method="Nelder-Mead").x.round(2)


def held_out_sd(rows: pd.DataFrame, mean: str, season: int) -> np.ndarray:
    """The page's ± for `season`'s rows around `mean`, with each position's
    line fitted on the other seasons in `rows`."""
    out = pd.Series(np.nan, index=rows.index[rows["season"] == season])
    for pos in OLD:
        p = rows[rows["position"] == pos]
        a, b = fit(p[p["season"] != season], mean)
        at = p.index[p["season"] == season]
        out[at] = np.maximum(a + b * rows.loc[at, mean], FLOOR)
    return out.to_numpy()


def lineups(df: pd.DataFrame, reps: int, rng) -> pd.DataFrame:
    """Random QB/2RB/2WR/TE/FLEX lineups from each week's top players, paired."""
    out = []
    by = "sleeper" if "sleeper" in df else "served"
    for (season, week), g in df.groupby(["season", "week"]):
        top = {p: g[g["position"] == p].nlargest(n, by).index.to_numpy() for p, n in POOL.items()}
        if any(len(top[p]) < n for p, n in POOL.items()):
            continue
        val = {c: g[c].to_dict() for c in ("served", "actual", "old", "new")}
        for _ in range(reps):
            d = {p: rng.permutation(v) for p, v in top.items()}
            flex = rng.permutation(np.concatenate([d["RB"][24:], d["WR"][24:]]))
            teams = [[d["QB"][i], d["TE"][i], *d["RB"][2 * i:2 * i + 2],
                      *d["WR"][2 * i:2 * i + 2], flex[i]] for i in range(12)]
            t = [(sum(val["served"][j] for j in x), sum(val["actual"][j] for j in x),
                  sum(val["old"][j] ** 2 for j in x), sum(val["new"][j] ** 2 for j in x))
                 for x in teams]
            out += [(season, week, a[0] - b[0], a[1] - b[1], (a[2] + b[2]) ** .5,
                     (a[3] + b[3]) ** .5) for a, b in zip(t[::2], t[1::2])]
    return pd.DataFrame(out, columns=["season", "week", "edge", "margin", "old", "new"])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--rows", type=Path, required=True)
    ap.add_argument("--reps", type=int, default=40)
    args = ap.parse_args(argv)
    df = pd.read_csv(args.rows) if args.rows.suffix == ".csv" else pd.read_parquet(args.rows)
    df = df[df["position"].isin(OLD) & (df["served"] >= MIN_SERVED)].reset_index(drop=True)
    last = df["season"].max()
    df["old"] = np.maximum(df["baseline"] * df["position"].map(OLD), FLOOR)
    df["new"] = np.nan
    for (pos, season), g in df.groupby(["position", "season"]):
        t = fit(df[(df["position"] == pos) & (df["season"] != season) & (df["season"] < last)])
        df.loc[g.index, "new"] = np.maximum(t[0] + t[1] * g["served"], FLOOR)
        if season == last:
            print(f"ships {pos}: {t[0]:.2f} + {t[1]:.2f} x projection")
    miss = (df["actual"] - df["served"]).abs()
    parts = ((f"before {last}", df["season"] < last), (str(last), df["season"] == last))
    for name, sel in parts:
        for s in ("old", "new"):
            c = crps(df["actual"], df["served"], df[s])[sel].mean()
            ins = (miss < df[s])[sel]
            print(f"{name} {s}: n={sel.sum()} inside 1 SD {ins.mean():.3f} CRPS {c:.4f} "
                  + str(ins.groupby(df["position"]).mean().round(3).to_dict()))
        d = (crps(df["actual"], df["served"], df["new"]) - crps(df["actual"], df["served"], df["old"]))
        print(f"{name}: seasons with a lower CRPS {(d[sel].groupby(df['season']).mean() < 0).sum()}")
    rng = np.random.default_rng(0)
    L = lineups(df, args.reps, rng)
    for s in ("old", "new"):
        L["ll_" + s] = -np.log(norm.cdf(np.where(L["margin"] > 0, 1, -1) * L["edge"] / L[s]))
    for name, sel in ((f"before {last}", L["season"] < last), (str(last), L["season"] == last)):
        q = L[sel]
        w = q.groupby(["season", "week"])[["ll_old", "ll_new"]].mean()
        x = (w["ll_new"] - w["ll_old"]).to_numpy()
        lo, hi = np.percentile(x[rng.integers(0, len(x), (3000, len(x)))].mean(1), [2.5, 97.5])
        z = [((q["margin"] - q["edge"]) / q[s]).std() for s in ("old", "new")]
        print(f"{name} lineups: log loss {w['ll_old'].mean():.4f} -> {w['ll_new'].mean():.4f} "
              f"[{lo:+.4f}, {hi:+.4f}], margin z-SD {z[0]:.3f} -> {z[1]:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
