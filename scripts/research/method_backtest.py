"""Can other learners improve the served stack, overall or by position? Reporting only.

    PYTHONPATH=src python scripts/research/method_backtest.py [--seasons 2019 ... 2025] [--live 2026]

Owner's question (2026-12-13), after a boom/bust study in which linear and
logistic regression, a decision tree, a random forest, gradient boosting,
k-nearest neighbours and k-means archetypes were compared: would any of them
make the weekly points projection better?

Each method is fitted as a CORRECTION to the served stack: per position, it
predicts `actual - served` from the shipped advanced columns plus the served
number and Sleeper's, on out-of-fold served numbers for the training seasons
(the same inner folds the served calibration uses). The candidate is
`served + k x correction`, k in SHRINKS, then mapped through the served
stack's own calibration line (monotone within position, so ordering is the
candidate's own). A correction that finds nothing predicts ~0 and ties.

  linear    ridge regression (lambda as the shipped ridge)
  tree      decision tree, depth 4, 200 rows per leaf
  forest    random forest, 300 trees, 50 rows per leaf, 40% of columns
  boosting  gradient boosting, 200 rounds, lr .03, 8 leaves, 100 rows/leaf
  knn       k-nearest neighbours, k = 200, standardised columns
  kmeans    8 k-means clusters on the standardised columns, a ridge on the
            cluster dummies (archetype effects)

Logistic regression predicts a yes/no and has no points form; it is not here.
Hyper-parameters are fixed in advance, not searched per fold.

Judge (as everywhere here): season-fold CV over --seasons, weeks >= 4,
players Sleeper projected; pairs within week and position among Sleeper >= 5.
A candidate clears the bar only if it beats the served stack on pairwise AND
MAE in EVERY fold, overall; the same bar is also reported per position.
--live adds the current season as one more held-out fold, never part of the
bar. Writes data/research/cache/tables/method_backtest.json and, under
GitHub Actions, a Markdown summary. It never writes the model.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import Ridge as SkRidge
from sklearn.neighbors import KNeighborsRegressor
from sklearn.tree import DecisionTreeRegressor

from gridiron.models import advanced as A
from gridiron.paths import RESEARCH_CACHE

sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_common import calibrate, fit_pos, load_script, predict_pos  # noqa: E402

OUT = RESEARCH_CACHE / "tables" / "method_backtest.json"
SERVED_SHRINK = 0.5
SHRINKS = [0.5, 1.0]
METHODS = ["linear", "tree", "forest", "boosting", "knn", "kmeans"]


class KMeansRidge:
    def __init__(self, k=8):
        self.k = k

    def fit(self, z, y):
        self.km = KMeans(self.k, n_init=10, random_state=0).fit(z)
        self.r = SkRidge(alpha=5.0).fit(np.eye(self.k)[self.km.labels_], y)
        return self

    def predict(self, z):
        return self.r.predict(np.eye(self.k)[self.km.predict(z)])


def make(name):
    return {"linear": lambda: SkRidge(alpha=5.0),
            "tree": lambda: DecisionTreeRegressor(max_depth=4, min_samples_leaf=200, random_state=0),
            "forest": lambda: RandomForestRegressor(n_estimators=300, min_samples_leaf=50, max_features=0.4,
                                                    n_jobs=-1, random_state=0),
            "boosting": lambda: HistGradientBoostingRegressor(learning_rate=0.03, max_iter=200, max_leaf_nodes=8,
                                                              min_samples_leaf=100, l2_regularization=5.0,
                                                              random_state=0),
            "knn": lambda: KNeighborsRegressor(n_neighbors=200),
            "kmeans": lambda: KMeansRidge(8)}[name]()


def design(df, cols, fill=None, mu=None, sd=None):
    x = df[cols].astype("float64")
    if fill is None:
        fill = x.mean().fillna(0.0)
    x = x.fillna(fill)
    if mu is None:
        mu, sd = x.mean(), x.std().replace(0, 1.0).fillna(1.0)
    return ((x - mu) / sd).to_numpy(), (fill, mu, sd)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--seasons", type=int, nargs="+", default=list(range(2019, 2026)))
    ap.add_argument("--live", type=int, default=None, help="one more held-out season, reported only")
    ap.add_argument("--min-week", type=int, default=4)
    args = ap.parse_args(argv)
    from nflreadpy.config import update_config
    update_config(cache_mode="filesystem", cache_dir=RESEARCH_CACHE / "nflreadpy",
                  cache_duration=7 * 86400, verbose=False)
    bt = load_script("projection_backtest", "scripts/research/projection_backtest.py")
    ab = load_script("advanced_model_backtest", "scripts/research/advanced_model_backtest.py")
    cw = load_script("returner_backtest", "scripts/research/returner_backtest.py").crosswalk()
    all_seasons = args.seasons + ([args.live] if args.live else [])
    shipped = A.AdvancedModel.load()
    cols = {p: [c for c in shipped.adv[p].cols if c != "sleeper"] for p in A.POSITIONS}
    two = {p: ["adv_oof", "sleeper", "baseline"] for p in A.POSITIONS}
    keep = lambda d: d.loc[(d["week"] >= args.min_week) & d["sleeper"].notna()].copy()  # noqa: E731
    print("building season tables", flush=True)
    tables = {s: keep(ab.season_table(s, cw, bt)) for s in all_seasons}
    for t in tables.values():
        t["resid"] = t["actual"] - t["sleeper"]

    def with_adv_oof(seasons):
        parts = []
        for s in seasons:
            others = [t for t in seasons if t != s] or [s]
            m = fit_pos(pd.concat([tables[t] for t in others]), cols, "actual")
            parts.append(tables[s].assign(adv_oof=predict_pos(m, tables[s]).clip(lower=0)))
        return pd.concat(parts)

    def served_raw(train_s, test):
        """The served stack's pre-calibration number (blend_weight_backtest's w0)."""
        train = pd.concat([tables[s] for s in train_s])
        adv = predict_pos(fit_pos(train, cols, "actual"), test).clip(lower=0)
        r = predict_pos(fit_pos(train, cols, "resid"), test)
        two_stage = predict_pos(fit_pos(with_adv_oof(train_s), two, "actual"),
                                test.assign(adv_oof=adv)).clip(lower=0)
        return ((test["sleeper"] + SERVED_SHRINK * r).clip(lower=0) + two_stage) / 2

    cands = [f"{m}@{k:g}" for m in METHODS for k in SHRINKS]
    systems = ["served", "sleeper_raw"] + cands

    def run(train_s, test_s):
        test = tables[test_s].copy()
        raw = served_raw(train_s, test)
        inner_rows = pd.concat([tables[s] for s in train_s])
        inner = pd.concat([served_raw([t for t in train_s if t != s], tables[s]) for s in train_s])
        test["served"], _ = calibrate(inner, inner_rows, raw, test)
        test["sleeper_raw"] = test["sleeper"]
        tr = inner_rows.assign(served_raw=inner.to_numpy())
        te = test.assign(served_raw=raw.to_numpy())
        for p in A.POSITIONS:
            c = cols[p] + ["served_raw", "sleeper"]
            a, b = tr["position"] == p, te["position"] == p
            ztr, prm = design(tr.loc[a], c)
            zte, _ = design(te.loc[b], c, *prm)
            y = (tr.loc[a, "actual"] - tr.loc[a, "served_raw"]).to_numpy()
            for m in METHODS:
                corr = make(m).fit(ztr, y).predict(zte)
                for k in SHRINKS:
                    te.loc[b, f"{m}@{k:g}"] = te.loc[b, "served_raw"] + k * corr
        for cnd in cands:
            # the served stack's calibration line, on the candidate's raw number
            test[cnd], _ = calibrate(inner, inner_rows, te[cnd], test)
        rel = test.loc[test["sleeper"] >= 5.0]

        def score(frame, rows):
            pw = bt.pairwise(frame, systems)
            return {"pairs": pw["n"], "systems": {s: {"pairwise": round(pw[s], 5),
                    "mae": round(float((rows[s] - rows["actual"]).abs().mean()), 4)} for s in systems}}
        res = {"rows": int(len(test)), "weeks": sorted(int(w) for w in test["week"].unique()),
               **score(rel, test),
               "by_pos": {p: score(rel.loc[rel["position"] == p], test.loc[test["position"] == p])
                          for p in A.POSITIONS}}
        print(test_s, res["pairs"], " ".join(f"{s}={res['systems'][s]['pairwise']:.4f}/{res['systems'][s]['mae']:.3f}"
                                             for s in systems), flush=True)
        return res

    folds = {t: run([s for s in args.seasons if s != t], t) for t in args.seasons}
    live = run(args.seasons, args.live) if args.live else None

    def agg(get):
        mean = {s: {m: round(float(np.mean([get(folds[t])[s][m] for t in folds])), 5) for m in ("pairwise", "mae")}
                for s in systems}
        bar = {}
        for s in systems:
            if s == "served":
                continue
            pw = sum(get(folds[t])[s]["pairwise"] > get(folds[t])["served"]["pairwise"] for t in folds)
            mae = sum(get(folds[t])[s]["mae"] < get(folds[t])["served"]["mae"] for t in folds)
            bar[s] = {"pairwise_folds": pw, "mae_folds": mae, "every_fold_both": pw == mae == len(folds)}
        return mean, bar

    mean, bar = agg(lambda f: f["systems"])
    by_pos = {p: dict(zip(("mean", "vs_served"), agg(lambda f, p=p: f["by_pos"][p]["systems"]))) for p in A.POSITIONS}
    res = {"written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "seasons": args.seasons, "live": args.live, "served": "mix_calibrated, shrink 0.5",
           "folds": folds, "mean": mean, "vs_served": bar, "by_pos": by_pos, "live_fold": live,
           "note": "reporting only; nothing here writes the model"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    md = summary(res, systems)
    print(md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(md)
    return 0


def table(mean, bar, systems, n):
    lines = ["| system | pairwise (mean) | MAE (mean) | folds better on pairwise | on MAE | both, every fold |",
             "|---|---|---|---|---|---|"]
    for s in systems:
        b = bar.get(s)
        cells = [f"{b['pairwise_folds']}/{n}", f"{b['mae_folds']}/{n}", "yes" if b["every_fold_both"] else "no"] \
            if b else ["served", "", ""]
        lines.append(f"| {s} | {mean[s]['pairwise']:.2%} | {mean[s]['mae']:.3f} | " + " | ".join(cells) + " |")
    return lines


def summary(res, systems) -> str:
    n = len(res["folds"])
    lines = [f"## Method backtest ({res['written']})", "",
             f"Season-fold CV {res['seasons'][0]}-{res['seasons'][-1]}, weeks >= 4, pairs among Sleeper >= 5. "
             "`method@k` = served stack + k x the method's correction. Reporting only.", "", "### All positions", ""]
    lines += table(res["mean"], res["vs_served"], systems, n)
    for p, d in res["by_pos"].items():
        lines += ["", f"### {p}", ""] + table(d["mean"], d["vs_served"], systems, n)
    if res["live_fold"]:
        lf = res["live_fold"]
        lines += ["", f"### Live season {res['live']}, weeks {lf['weeks'][0]}-{lf['weeks'][-1]} "
                  f"({lf['pairs']} pairs, not part of the bar)", "", "| system | pairwise | MAE |", "|---|---|---|"]
        lines += [f"| {s} | {lf['systems'][s]['pairwise']:.2%} | {lf['systems'][s]['mae']:.3f} |" for s in systems]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
