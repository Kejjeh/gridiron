"""Should the served stack lean further toward Sleeper? Out of sample, reporting only.

    PYTHONPATH=src python scripts/research/blend_weight_backtest.py [--seasons 2019 ... 2025] [--live 2026]

The page serves the stack (`stack_form` mix_calibrated, shrink 0.5): the mean
of (Sleeper + 0.5 x residual ridge) and the two-stage ridge on [adv, sleeper,
baseline], calibrated per position by a median line. Through week 11 of 2026
Sleeper alone ordered start/sit slightly better on the weekly ledger (59.2%
against 58.4%) while the stack had the smaller error. This asks whether a
different weight would have done better, on seasons it never saw.

Candidates, every one calibrated per position by the median line fit on
inner-fold predictions (as the served form is):
  w<k>       (1 - k) x the served mix + k x Sleeper, k in WEIGHTS; w0 is the
             served stack, w1 is Sleeper alone (calibrated)
  shrink<k>  the served form with the residual's shrink at k instead of 0.5
             (smaller = the residual half sits closer to Sleeper)
plus raw Sleeper, as the ledger grades it.

Judge: season-fold CV over --seasons (each held out in turn; adv and the
calibration lines out of fold), weeks >= 4, players Sleeper projected; pairs
within week and position among Sleeper >= 5. A candidate clears the bar only
if it beats the served stack on pairwise AND MAE in EVERY fold. --live adds
that season as one more held-out fold, trained on every --season, through the
newest week nflverse has scored: reported beside the folds, never part of the
bar. Writes data/research/cache/tables/blend_weight_backtest.json and, under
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

from gridiron.models import advanced as A
from gridiron.paths import RESEARCH_CACHE

sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_common import calibrate, fit_pos, load_script, predict_pos  # noqa: E402

OUT = RESEARCH_CACHE / "tables" / "blend_weight_backtest.json"
SERVED_SHRINK = 0.5
WEIGHTS = [0.0, 0.1, 0.25, 0.4, 0.5, 0.75, 1.0]
SHRINKS = [0.0, 0.25]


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

    def raw_forms(train_s, test):
        """Every candidate's pre-calibration number for `test`, fit on `train_s`."""
        train = pd.concat([tables[s] for s in train_s])
        adv = predict_pos(fit_pos(train, cols, "actual"), test).clip(lower=0)
        r = predict_pos(fit_pos(train, cols, "resid"), test)
        two_stage = predict_pos(fit_pos(with_adv_oof(train_s), two, "actual"),
                                test.assign(adv_oof=adv)).clip(lower=0)
        out = pd.DataFrame(index=test.index)
        mix = ((test["sleeper"] + SERVED_SHRINK * r).clip(lower=0) + two_stage) / 2
        for w in WEIGHTS:
            out[f"w{w:g}"] = (1 - w) * mix + w * test["sleeper"]
        for k in SHRINKS:
            out[f"shrink{k:g}"] = ((test["sleeper"] + k * r).clip(lower=0) + two_stage) / 2
        return out

    cands = [f"w{w:g}" for w in WEIGHTS] + [f"shrink{k:g}" for k in SHRINKS]
    systems = ["sleeper_raw"] + cands

    def run(train_s, test_s):
        test = tables[test_s].copy()
        raw = raw_forms(train_s, test)
        inner = pd.concat([raw_forms([t for t in train_s if t != s], tables[s]) for s in train_s])
        inner_rows = pd.concat([tables[s] for s in train_s])
        for c in cands:
            test[c], _ = calibrate(inner[c], inner_rows, raw[c], test)
        test["sleeper_raw"] = test["sleeper"]
        rel = test.loc[test["sleeper"] >= 5.0]
        pw = bt.pairwise(rel, systems)
        res = {"rows": int(len(test)), "pairs": pw["n"], "weeks": sorted(int(w) for w in test["week"].unique()),
               "systems": {s: {"pairwise": round(pw[s], 5),
                               "mae": round(float((test[s] - test["actual"]).abs().mean()), 4)}
                           for s in systems}}
        print(test_s, pw["n"], " ".join(f"{s}={res['systems'][s]['pairwise']:.4f}/{res['systems'][s]['mae']:.3f}"
                                        for s in systems), flush=True)
        return res

    folds = {t: run([s for s in args.seasons if s != t], t) for t in args.seasons}
    live = run(args.seasons, args.live) if args.live else None
    mean = {s: {m: round(float(np.mean([folds[t]["systems"][s][m] for t in folds])), 5)
                for m in ("pairwise", "mae")} for s in systems}

    def versus(s, ref="w0"):
        pw = sum(folds[t]["systems"][s]["pairwise"] > folds[t]["systems"][ref]["pairwise"] for t in folds)
        mae = sum(folds[t]["systems"][s]["mae"] < folds[t]["systems"][ref]["mae"] for t in folds)
        return {"pairwise_folds": pw, "mae_folds": mae, "every_fold_both": pw == mae == len(folds)}
    bar = {s: versus(s) for s in systems if s != "w0"}
    res = {"written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "seasons": args.seasons, "live": args.live, "served": "w0 (mix_calibrated, shrink 0.5)",
           "folds": folds, "mean": mean, "live_fold": live, "vs_served": bar,
           "note": "reporting only; nothing here writes the model"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    md = summary(res, systems)
    print(md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(md)
    return 0


def summary(res, systems) -> str:
    n = len(res["folds"])
    lines = [f"## Blend weight backtest ({res['written']})", "",
             f"Season-fold CV {res['seasons'][0]}-{res['seasons'][-1]}, weeks >= 4, pairs among Sleeper >= 5. "
             "w0 is the served stack; wK leans K of the way to Sleeper. Reporting only.", "",
             "| system | pairwise (mean) | MAE (mean) | folds better on pairwise | on MAE | both, every fold |",
             "|---|---|---|---|---|---|"]
    for s in systems:
        b = res["vs_served"].get(s)
        cells = [f"{b['pairwise_folds']}/{n}", f"{b['mae_folds']}/{n}", "yes" if b["every_fold_both"] else "no"] \
            if b else ["served", "", ""]
        lines.append(f"| {s} | {res['mean'][s]['pairwise']:.2%} | {res['mean'][s]['mae']:.3f} | " + " | ".join(cells) + " |")
    if res["live_fold"]:
        lf = res["live_fold"]
        lines += ["", f"Live season {res['live']}, weeks {lf['weeks'][0]}-{lf['weeks'][-1]} "
                  f"({lf['pairs']} pairs, not part of the bar):", "", "| system | pairwise | MAE |", "|---|---|---|"]
        lines += [f"| {s} | {lf['systems'][s]['pairwise']:.2%} | {lf['systems'][s]['mae']:.3f} |" for s in systems]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
