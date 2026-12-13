"""Does a player's own record against his projection help? Out of sample, reporting only.

    PYTHONPATH=src python scripts/research/bias_correction_backtest.py [--seasons 2019 ... 2025] [--live 2026]

Owner's question (2026-12-13), after week 14: a TE Sleeper projected 7.2 was
started over a free agent projected 5.3. The starter had scored 5.1 a game
against 6.9 projected all season (beat it 4 times in 11); he scored 2.7, the
free agent 17. Should a player who keeps missing his projection have it
corrected?

The correction is the player's mean miss this season so far (actual minus
projection, weeks before the one predicted), shrunk toward zero by empirical
Bayes: `n / (n + k) x mean`, with k = within-player variance / between-player
variance of the miss, estimated per position on the TRAINING seasons only
(method of moments over player-seasons with at least 2 games). A player with
no game yet this season gets no correction.

Candidates, fixed before the run:
  served             the served stack (mix_calibrated, shrink 0.5), out of fold
  served+sl@<s>      served + s x the shrunk miss against SLEEPER (the miss the
                     owner saw), s in SCALES
  served+st@<s>      served + s x the shrunk miss against the served stack itself
  served+sl_raw      served + the unshrunk mean miss against Sleeper once he has
                     3 games (what "he's averaging 1.8 under" reads as)
  sleeper_raw        Sleeper alone
  sleeper+sl@1       Sleeper + the shrunk miss against Sleeper (the question for
                     a page that shows Sleeper's number, as nfl-gamezone does)

The served board blends player props into the stack (props_blend_v1, 2026
week 15 on); props have history only from 2024, so the bar is set against the
stack, the props blend's own base.

Judge (as everywhere here): season-fold CV over --seasons, weeks >= 4,
players Sleeper projected; pairs within week and position among Sleeper >= 5.
A served+ candidate clears the bar only if it beats the served stack on
pairwise AND MAE in EVERY fold; sleeper+sl@1 is judged the same way against
Sleeper alone. Also reported: what the flagged players did NEXT - rows where
the owner's chronic rule fires (>= 4 games, mean miss >= 1.5 points either
way, beat the projection in under 40% or over 60% of them) and the miss that
followed, against Sleeper and against the served stack.
--live adds the current season as one more held-out fold, never part of the
bar. Writes data/research/cache/tables/bias_correction_backtest.json and,
under GitHub Actions, a Markdown summary. It never writes the model.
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

OUT = RESEARCH_CACHE / "tables" / "bias_correction_backtest.json"
SERVED_SHRINK = 0.5
SCALES = [0.5, 1.0]
RAW_MIN_GAMES = 3
CHRONIC = {"min_games": 4, "gap": 1.5, "beat_below": 0.4, "beat_above": 0.6}


def history(df: pd.DataFrame, resid: str) -> pd.DataFrame:
    """Per row: games before this week this season, their mean `resid`, and
    how many beat the projection (resid > 0). Never includes the row itself."""
    d = df[["season", "gsis_id", "week", resid]].sort_values(["season", "gsis_id", "week"])
    g = d.groupby(["season", "gsis_id"], sort=False)[resid]
    n = g.cumcount()
    s = g.cumsum() - d[resid]
    beat = (d[resid] > 0).astype(float).groupby([d["season"], d["gsis_id"]]).cumsum() - (d[resid] > 0)
    return pd.DataFrame({"n": n, "mean": (s / n.replace(0, np.nan)).fillna(0.0), "beat": beat},
                        index=d.index).reindex(df.index)


def estimate_k(df: pd.DataFrame, resid: str) -> dict:
    """k = sigma^2 / tau^2 per position, method of moments over player-seasons
    with >= 2 games. tau^2 <= 0 (no stable player effect) -> inf (no correction)."""
    out = {}
    for p in A.POSITIONS:
        g = df.loc[df["position"] == p].groupby(["season", "gsis_id"])[resid]
        st = pd.DataFrame({"n": g.size(), "m": g.mean(), "v": g.var(ddof=1)})
        st = st.loc[st["n"] >= 2]
        if st.empty:
            out[p] = float("inf")
            continue
        sigma2 = float(((st["n"] - 1) * st["v"]).sum() / (st["n"] - 1).sum())
        w = st["n"] / st["n"].sum()
        mbar = float((w * st["m"]).sum())
        between = float((w * (st["m"] - mbar) ** 2).sum())
        tau2 = between - float((w * sigma2 / st["n"]).sum())
        out[p] = sigma2 / tau2 if tau2 > 1e-6 else float("inf")
    return out


def shrunk(h: pd.DataFrame, pos: pd.Series, k: dict) -> pd.Series:
    kk = pos.map(k).astype(float)
    f = np.where(np.isfinite(kk), h["n"] / (h["n"] + kk.where(np.isfinite(kk), 1.0)), 0.0)
    return pd.Series(f * h["mean"].to_numpy(), index=h.index)


def chronic(h: pd.DataFrame) -> pd.Series:
    share = h["beat"] / h["n"].replace(0, np.nan)
    c = CHRONIC
    over = (h["mean"] <= -c["gap"]) & (share < c["beat_below"])      # projection too high
    under = (h["mean"] >= c["gap"]) & (share > c["beat_above"])      # projection too low
    return pd.Series(np.where(h["n"] < c["min_games"], "", np.where(over, "over", np.where(under, "under", ""))),
                     index=h.index)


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
    print("building season tables", flush=True)
    full = {}
    for s in all_seasons:
        t = ab.season_table(s, cw, bt)
        t = t.loc[t["sleeper"].notna()].copy()
        t["resid"] = t["actual"] - t["sleeper"]
        # The record against Sleeper uses every week he played, weeks 1-3 too:
        # the page the owner reads has those weeks.
        h = history(t, "resid")
        t["sl_n"], t["sl_mean"], t["sl_beat"] = h["n"], h["mean"], h["beat"]
        full[s] = t
    tables = {s: full[s].loc[full[s]["week"] >= args.min_week].copy() for s in all_seasons}

    def with_adv_oof(seasons):
        parts = []
        for s in seasons:
            others = [t for t in seasons if t != s] or [s]
            m = fit_pos(pd.concat([tables[t] for t in others]), cols, "actual")
            parts.append(tables[s].assign(adv_oof=predict_pos(m, tables[s]).clip(lower=0)))
        return pd.concat(parts)

    def served_raw(train_s, test):
        train = pd.concat([tables[s] for s in train_s])
        adv = predict_pos(fit_pos(train, cols, "actual"), test).clip(lower=0)
        r = predict_pos(fit_pos(train, cols, "resid"), test)
        two_stage = predict_pos(fit_pos(with_adv_oof(train_s), two, "actual"),
                                test.assign(adv_oof=adv)).clip(lower=0)
        return ((test["sleeper"] + SERVED_SHRINK * r).clip(lower=0) + two_stage) / 2

    sl_c = [f"served+sl@{s:g}" for s in SCALES]
    st_c = [f"served+st@{s:g}" for s in SCALES]
    served_cands = sl_c + st_c + ["served+sl_raw"]
    systems = ["served", "sleeper_raw", "sleeper+sl@1"] + served_cands

    def run(train_s, test_s):
        test = tables[test_s].copy()
        inner_rows = pd.concat([tables[s] for s in train_s])
        inner_raw = pd.concat([served_raw([t for t in train_s if t != s], tables[s]) for s in train_s])
        test["served"], _ = calibrate(inner_raw, inner_rows, served_raw(train_s, test), test)
        # Training seasons' served numbers, out of fold, for k against the stack.
        ir, iw = inner_rows.reset_index(drop=True), inner_raw.reset_index(drop=True)
        inner_served, _ = calibrate(iw, ir, iw, ir)
        tr = ir.assign(st_resid=ir["actual"] - inner_served)
        k_sl = estimate_k(pd.concat([full[s] for s in train_s]), "resid")
        k_st = estimate_k(tr, "st_resid")
        test["st_resid"] = test["actual"] - test["served"]
        hs = history(test, "st_resid")
        hl = test[["sl_n", "sl_mean", "sl_beat"]].set_axis(["n", "mean", "beat"], axis=1)
        b_sl = shrunk(hl, test["position"], k_sl)
        b_st = shrunk(hs, test["position"], k_st)
        test["sleeper_raw"] = test["sleeper"]
        test["sleeper+sl@1"] = (test["sleeper"] + b_sl).clip(lower=0)
        for s in SCALES:
            test[f"served+sl@{s:g}"] = (test["served"] + s * b_sl).clip(lower=0)
            test[f"served+st@{s:g}"] = (test["served"] + s * b_st).clip(lower=0)
        raw = np.where(hl["n"] >= RAW_MIN_GAMES, hl["mean"], 0.0)
        test["served+sl_raw"] = (test["served"] + raw).clip(lower=0)
        rel = test.loc[test["sleeper"] >= 5.0]

        def score(frame, rows):
            pw = bt.pairwise(frame, systems)
            return {"pairs": pw["n"], "systems": {s: {"pairwise": round(pw[s], 5),
                    "mae": round(float((rows[s] - rows["actual"]).abs().mean()), 4)} for s in systems}}

        flag = chronic(hl)
        flagged = {}
        for kind in ("over", "under"):
            f = test.loc[flag == kind]
            flagged[kind] = {"rows": int(len(f)),
                             "past_miss": round(float(f["sl_mean"].mean()), 3) if len(f) else None,
                             "next_miss_vs_sleeper": round(float(f["resid"].mean()), 3) if len(f) else None,
                             "next_miss_vs_served": round(float(f["st_resid"].mean()), 3) if len(f) else None,
                             "next_beat_sleeper": round(float((f["resid"] > 0).mean()), 3) if len(f) else None}
        res = {"rows": int(len(test)), "weeks": sorted(int(w) for w in test["week"].unique()),
               "k_sleeper": {p: round(v, 2) for p, v in k_sl.items()},
               "k_served": {p: round(v, 2) for p, v in k_st.items()},
               **score(rel, test),
               "by_pos": {p: score(rel.loc[rel["position"] == p], test.loc[test["position"] == p])
                          for p in A.POSITIONS},
               "flagged": flagged}
        print(test_s, res["pairs"], " ".join(f"{s}={res['systems'][s]['pairwise']:.4f}/{res['systems'][s]['mae']:.3f}"
                                             for s in systems), "k_sl", res["k_sleeper"], "flagged", flagged,
              flush=True)
        return res

    folds = {t: run([s for s in args.seasons if s != t], t) for t in args.seasons}
    live = run(args.seasons, args.live) if args.live else None

    def ref_of(s):
        return "sleeper_raw" if s.startswith("sleeper+") else "served"

    def agg(get):
        mean = {s: {m: round(float(np.mean([get(folds[t])[s][m] for t in folds])), 5) for m in ("pairwise", "mae")}
                for s in systems}
        bar = {}
        for s in systems:
            if s in ("served", "sleeper_raw"):
                continue
            ref = ref_of(s)
            pw = sum(get(folds[t])[s]["pairwise"] > get(folds[t])[ref]["pairwise"] for t in folds)
            mae = sum(get(folds[t])[s]["mae"] < get(folds[t])[ref]["mae"] for t in folds)
            bar[s] = {"against": ref, "pairwise_folds": pw, "mae_folds": mae, "every_fold_both": pw == mae == len(folds)}
        return mean, bar

    mean, bar = agg(lambda f: f["systems"])
    by_pos = {p: dict(zip(("mean", "vs_ref"), agg(lambda f, p=p: f["by_pos"][p]["systems"]))) for p in A.POSITIONS}
    res = {"written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "seasons": args.seasons, "live": args.live, "served": "mix_calibrated, shrink 0.5",
           "chronic_rule": CHRONIC, "folds": folds, "mean": mean, "vs_ref": bar, "by_pos": by_pos,
           "live_fold": live, "note": "reporting only; nothing here writes the model"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    md = summary(res, systems)
    print(md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(md)
    return 0


def table(mean, bar, systems, n):
    lines = ["| system | pairwise (mean) | MAE (mean) | against | folds better on pairwise | on MAE | both, every fold |",
             "|---|---|---|---|---|---|---|"]
    for s in systems:
        b = bar.get(s)
        cells = [b["against"], f"{b['pairwise_folds']}/{n}", f"{b['mae_folds']}/{n}",
                 "yes" if b["every_fold_both"] else "no"] if b else ["reference", "", "", ""]
        lines.append(f"| {s} | {mean[s]['pairwise']:.2%} | {mean[s]['mae']:.3f} | " + " | ".join(cells) + " |")
    return lines


def flagged_lines(res):
    lines = ["| fold | kind | rows | past miss vs Sleeper | next miss vs Sleeper | next beat Sleeper | next miss vs served |",
             "|---|---|---|---|---|---|---|"]
    rows = list(res["folds"].items()) + ([(f"{res['live']} (live)", res["live_fold"])] if res["live_fold"] else [])
    for t, f in rows:
        for kind, d in f["flagged"].items():
            if not d["rows"]:
                continue
            lines.append(f"| {t} | {kind} | {d['rows']} | {d['past_miss']:+.2f} | {d['next_miss_vs_sleeper']:+.2f} | "
                         f"{d['next_beat_sleeper']:.0%} | {d['next_miss_vs_served']:+.2f} |")
    return lines


def summary(res, systems) -> str:
    n = len(res["folds"])
    lines = [f"## Bias correction backtest ({res['written']})", "",
             f"Season-fold CV {res['seasons'][0]}-{res['seasons'][-1]}, weeks >= 4, pairs among Sleeper >= 5. "
             "`+sl` = the player's shrunk miss against Sleeper so far this season, `+st` = against the served "
             "stack; `@s` scales it. Reporting only.", "", "### All positions", ""]
    lines += table(res["mean"], res["vs_ref"], systems, n)
    for p, d in res["by_pos"].items():
        lines += ["", f"### {p}", ""] + table(d["mean"], d["vs_ref"], systems, n)
    lines += ["", "### What chronic over/under-performers did next", ""] + flagged_lines(res)
    if res["live_fold"]:
        lf = res["live_fold"]
        lines += ["", f"### Live season {res['live']}, weeks {lf['weeks'][0]}-{lf['weeks'][-1]} "
                  f"({lf['pairs']} pairs, not part of the bar)", "", "| system | pairwise | MAE |", "|---|---|---|"]
        lines += [f"| {s} | {lf['systems'][s]['pairwise']:.2%} | {lf['systems'][s]['mae']:.3f} |" for s in systems]
        lines += ["", f"k against Sleeper (live fit): {lf['k_sleeper']}; against served: {lf['k_served']}"]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
