"""Does blending a props-derived projection into the served stack help? Reporting only.

    PYTHONPATH=src python scripts/research/props_blend_backtest.py --props-csv PATH [--live 2026]

Asked 2026-12-13 by the owner about a site whose weekly
projections are medians built from consensus player props (anytime TD,
yardage, receptions, pass TDs, interceptions). Its numbers are not in this
repository and never will be (no licence to republish them): the CSV is
supplied at run time and holds `season, week, gsis_id, props` (league-scored
points, joined on a stable id, rule 3). Any props-derived projection with
that shape can be tested the same way, gridiron's own `market_v1` included.

The served stack is rebuilt exactly as `blend_weight_backtest.py` builds it
(mix_calibrated, shrink 0.5), each season out of fold (trained on 2019-2025
minus the test season; the live season on all of them). Candidates are fixed
in advance, nothing is fitted on the test data:
  b<w>   (1 - w) x served + w x props where a props number exists, else served
plus Sleeper and the props number alone, graded on the rows props covers.

Judge: weeks >= 4, pairs within season, week and position among Sleeper >= 5.
A candidate clears the bar only if it beats served on pairwise AND MAE in every
season that has props (2024 from week 4, 2025, and the live season). Per-week
win counts and a bootstrap interval over weeks are reported beside it. Writes
data/research/cache/tables/props_blend_backtest.json. It never writes the model.
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from gridiron.models import advanced as A
from gridiron.paths import RESEARCH_CACHE

sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_common import calibrate, fit_pos, load_script, predict_pos  # noqa: E402

OUT = RESEARCH_CACHE / "tables" / "props_blend_backtest.json"
WEIGHTS = (0.1, 0.25, 0.5, 0.75)
SERVED_SHRINK = 0.5


def served_tables(seasons, live, test_seasons, min_week):
    """{season: table with `actual`, `sleeper`, `stack`} for each test season, out of fold."""
    bt = load_script("projection_backtest", "scripts/research/projection_backtest.py")
    ab = load_script("advanced_model_backtest", "scripts/research/advanced_model_backtest.py")
    cw = load_script("returner_backtest", "scripts/research/returner_backtest.py").crosswalk()
    shipped = A.AdvancedModel.load()
    cols = {p: [c for c in shipped.adv[p].cols if c != "sleeper"] for p in A.POSITIONS}
    two = {p: ["adv_oof", "sleeper", "baseline"] for p in A.POSITIONS}
    tables = {}
    for s in seasons + ([live] if live else []):
        t = ab.season_table(s, cw, bt)
        tables[s] = t.loc[(t["week"] >= min_week) & t["sleeper"].notna()].copy()
        tables[s]["resid"] = tables[s]["actual"] - tables[s]["sleeper"]

    def with_adv_oof(ss):
        parts = []
        for s in ss:
            m = fit_pos(pd.concat([tables[t] for t in ss if t != s] or [tables[s]]), cols, "actual")
            parts.append(tables[s].assign(adv_oof=predict_pos(m, tables[s]).clip(lower=0)))
        return pd.concat(parts)

    def mix(train_s, test):
        train = pd.concat([tables[s] for s in train_s])
        adv = predict_pos(fit_pos(train, cols, "actual"), test).clip(lower=0)
        r = predict_pos(fit_pos(train, cols, "resid"), test)
        ts = predict_pos(fit_pos(with_adv_oof(train_s), two, "actual"), test.assign(adv_oof=adv)).clip(lower=0)
        return ((test["sleeper"] + SERVED_SHRINK * r).clip(lower=0) + ts) / 2

    out = {}
    for s in test_seasons:
        train_s = [t for t in seasons if t != s]
        test = tables[s].copy()
        inner = pd.concat([mix([t for t in train_s if t != u], tables[u]) for u in train_s])
        test["stack"], _ = calibrate(inner, pd.concat([tables[u] for u in train_s]), mix(train_s, test), test)
        out[s] = test.assign(season=s)
    return out


def pair_hits(frame, systems):
    rows = []
    for (s, w, _p), g in frame.groupby(["season", "week", "position"]):
        v = g[["actual"] + systems].to_numpy(dtype=float)
        for i, j in itertools.combinations(range(len(v)), 2):
            a, b = v[i], v[j]
            if a[0] == b[0]:
                continue
            truth = a[0] > b[0]
            rows.append((s, w, *[(a[k] != b[k]) and ((a[k] > b[k]) == truth) for k in range(1, len(systems) + 1)]))
    return pd.DataFrame(rows, columns=["season", "week"] + systems)


def grade(frame, systems, ref="stack"):
    hits = pair_hits(frame, systems)
    err = frame.assign(**{s: (frame[s] - frame["actual"]).abs() for s in systems})
    res = {"rows": int(len(frame)), "pairs": int(len(hits)), "systems": {}}
    wk_pw = hits.groupby(["season", "week"])[systems].mean()
    wk_mae = err.groupby(["season", "week"])[systems].mean()
    ref_by = {int(y): {"pairwise": float(hits.loc[hits.season == y, ref].mean()),
                       "mae": float(err.loc[err.season == y, ref].mean())}
              for y in sorted(frame["season"].unique())}
    for s in systems:
        r = {"pairwise": round(float(hits[s].mean()), 4), "mae": round(float(err[s].mean()), 3),
             "by_season": {int(y): {"pairwise": round(float(hits.loc[hits.season == y, s].mean()), 4),
                                    "mae": round(float(err.loc[err.season == y, s].mean()), 3)}
                           for y in sorted(frame["season"].unique())}}
        if s != ref:
            d = (wk_pw[s] - wk_pw[ref]).to_numpy()
            rng = np.random.default_rng(0)
            boot = [rng.choice(d, len(d)).mean() for _ in range(4000)]
            r["vs_served"] = {
                "weeks": int(len(d)), "pairwise_week_wins": int((d > 0).sum()),
                "mae_week_wins": int((wk_mae[s] < wk_mae[ref]).sum()),
                "pairwise_diff_pp": round(100 * float(d.mean()), 2),
                "ci95_pp": [round(100 * float(np.percentile(boot, q)), 2) for q in (2.5, 97.5)],
                "every_season_both": all(
                    r["by_season"][y]["pairwise"] > ref_by[y]["pairwise"] and r["by_season"][y]["mae"] < ref_by[y]["mae"]
                    for y in ref_by)}
        res["systems"][s] = r
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--props-csv", type=Path, required=True)
    ap.add_argument("--seasons", type=int, nargs="+", default=list(range(2019, 2026)))
    ap.add_argument("--live", type=int, default=None)
    ap.add_argument("--min-week", type=int, default=4)
    args = ap.parse_args(argv)
    from nflreadpy.config import update_config
    update_config(cache_mode="filesystem", cache_dir=RESEARCH_CACHE / "nflreadpy",
                  cache_duration=7 * 86400, verbose=False)
    props = pd.read_csv(args.props_csv, dtype={"gsis_id": str})
    if props.duplicated(["season", "week", "gsis_id"]).any():
        raise SystemExit("props CSV has duplicate (season, week, gsis_id) rows")
    test_seasons = sorted(s for s in props["season"].unique() if s in args.seasons + [args.live])
    served = served_tables(args.seasons, args.live, test_seasons, args.min_week)
    df = pd.concat(served.values()).merge(props[["season", "week", "gsis_id", "props"]],
                                          on=["season", "week", "gsis_id"], how="left")
    df = df.loc[df["sleeper"] >= 5.0].copy()
    for w in WEIGHTS:
        df[f"b{w:g}"] = np.where(df["props"].notna(), (1 - w) * df["stack"] + w * df["props"].fillna(0), df["stack"])
    blends = [f"b{w:g}" for w in WEIGHTS]
    covered = df.loc[df["props"].notna()]
    res = {"test_seasons": [int(s) for s in test_seasons], "live": args.live,
           "all_rows": grade(df, ["stack"] + blends),
           "props_covered": grade(covered, ["stack", "sleeper", "props"] + blends),
           # each weight against the one served since 2026-12-13 (0.25), same rows
           "all_rows_vs_b0.25": grade(df, blends, ref="b0.25"),
           "note": "reporting only; nothing here writes the model"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
