"""Does a player's history beyond this season help the page's number? Out of sample, reporting only.

    PYTHONPATH=src python scripts/research/career_history_backtest.py [--seasons 2019 ... 2025] [--live 2026]

The weekly model (`advanced_v1`) reads this season only from week 4: season to
date, the last three games, the last game. Anything older reaches the page
only through Sleeper's projection inside the stack. Josh Jacobs (2026-12-06)
showed the gap: three 2026 games, the last cut short by an injury, against
15-17 points a game over 2024-25.

Candidate blocks, every one from data before the week being projected:
  +prev     last season's points per game over FULL games (>= 4), has_prev
  +career   the same over the last three seasons, has_prev
  +early    both, weighted 4 / (4 + games this season), so history fades
  +age      age on 1 September and its square around 27
  +clean    this season's points per game with injury-shortened games left
            out (snap share under half his median so far), whether his last
            game was one, how many he has had
  +all      everything above

A game is injury-shortened when his offensive snap share is under half his
median for the season (prior seasons) or for the weeks so far (this season).

Judge: season-fold cross-validation over --seasons (each held out in turn,
the others train), weeks >= 4, players Sleeper projected; pairs within week
and position among Sleeper >= 5, as the shipped evidence. Each block is added
to `adv` (the model alone) and to `stack` (the model with Sleeper's
projection as a column, as role_change_backtest.py approximates the page). A
block clears the bar only if its stack beats the plain stack on pairwise AND
MAE in EVERY fold. --live adds that season as one more held-out fold, trained
on every --season, through the newest week nflverse has scored: it is what a
weekly run adds, reported beside the folds and never part of the bar.

Writes data/research/cache/tables/career_history_backtest.json and, under
GitHub Actions, a Markdown summary of the run. It never writes the model.
Doc: docs/research/CAREER_HISTORY_BACKTEST.md.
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
from gridiron.usage import player_weeks

from research_common import load_script  # noqa: E402

OUT = RESEARCH_CACHE / "tables" / "career_history_backtest.json"
FIRST_HISTORY_SEASON = 2013        # three seasons before 2016, more than the folds need
MIN_FULL_GAMES = 4
SHORT_SNAP_FRACTION = 0.5
HIST = {
    "+prev": ["ppg_prev", "has_prev"],
    "+career": ["ppg_car", "has_prev"],
    "+early": ["prev_early", "car_early", "has_prev"],
    "+age": ["age", "age2"],
    "+clean": ["ppg_clean", "last_short", "n_short"],
}
HIST["+all"] = sorted({c for cols in HIST.values() for c in cols})
SETS = {"plain": [], **HIST}


def history_weeks(seasons, cw) -> pd.DataFrame:
    """Every skill player-week since FIRST_HISTORY_SEASON, scored under the league's rules."""
    import nflreadpy as nfl
    out = []
    for s in seasons:
        wk = nfl.load_player_stats([s], summary_level="week").to_pandas()
        wk = wk.loc[(wk["season_type"] == "REG") & wk["position"].isin(A.POSITIONS)]
        sn = nfl.load_snap_counts([s]).to_pandas()
        f = player_weeks(wk, sn, cw)
        out.append(f[["gsis_id", "season", "week", "league_points", "offense_pct"]])
    return pd.concat(out, ignore_index=True)


def short_games(f: pd.DataFrame, by) -> pd.Series:
    med = f.groupby(by)["offense_pct"].transform("median")
    return f["offense_pct"].notna() & med.notna() & (f["offense_pct"] < SHORT_SNAP_FRACTION * med)


def add_history(t: pd.DataFrame, weeks: pd.DataFrame, births: pd.DataFrame) -> pd.DataFrame:
    w = weeks.assign(short=short_games(weeks, ["gsis_id", "season"]))
    w["full_pts"] = w["league_points"].where(~w["short"])
    s = (w.groupby(["gsis_id", "season"])
         .agg(g_full=("short", lambda x: int((~x).sum())), full_pts=("full_pts", "sum"))
         .reset_index())
    prev = s.loc[s["g_full"] >= MIN_FULL_GAMES].assign(
        season=lambda d: d["season"] + 1, ppg_prev=lambda d: d["full_pts"] / d["g_full"])
    car = []
    for season in t["season"].unique():
        c = s.loc[s["season"].between(season - 3, season - 1)].groupby("gsis_id")[["full_pts", "g_full"]].sum()
        c = c.loc[c["g_full"] >= MIN_FULL_GAMES]
        car.append(pd.DataFrame({"gsis_id": c.index, "season": season,
                                 "ppg_car": (c["full_pts"] / c["g_full"]).to_numpy()}))
    t = (t.merge(prev[["gsis_id", "season", "ppg_prev"]], on=["gsis_id", "season"], how="left")
          .merge(pd.concat(car), on=["gsis_id", "season"], how="left"))
    t["has_prev"] = t["ppg_prev"].notna().astype(int)
    t = t.merge(births, on="gsis_id", how="left")
    t["age"] = (pd.to_datetime(t["season"].astype(str) + "-09-01") - t["birth_date"]).dt.days / 365.25
    t["age2"] = (t["age"] - 27.0) ** 2
    clean = []
    for (season, wk), _ in t.groupby(["season", "week"]):
        f = weeks.loc[(weeks["season"] == season) & (weeks["week"] < wk)].sort_values("week")
        if not len(f):
            continue
        short = short_games(f, ["gsis_id"])
        f = f.assign(short=short.astype(int), cl=f["league_points"].where(~short))
        g = f.groupby("gsis_id").agg(ppg_clean=("cl", "mean"), n_short=("short", "sum"),
                                     last_short=("short", "last"), games=("week", "count"))
        clean.append(g.reset_index().assign(season=season, week=wk))
    t = t.merge(pd.concat(clean), on=["gsis_id", "season", "week"], how="left")
    fade = 4.0 / (4.0 + t["games"].fillna(0))
    t["prev_early"], t["car_early"] = t["ppg_prev"] * fade, t["ppg_car"] * fade
    return t


def fit(train, cols, extra, stack):
    return {p: A.Ridge.fit(train.loc[train["position"] == p], train.loc[train["position"] == p, "actual"],
                           cols[p] + extra + (["sleeper"] if stack else [])) for p in A.POSITIONS}


def predict(models, df):
    out = pd.Series(index=df.index, dtype="float64")
    for p, m in models.items():
        sel = df["position"] == p
        out[sel] = m.predict(df[sel]).clip(min=0.0)
    return out


def score(test, systems, bt) -> dict:
    rel = test.loc[test["sleeper"] >= 5.0]
    pw = bt.pairwise(rel, systems)
    subsets = {"weeks 4-6": rel["week"] <= 6, "last game short": rel["last_short"] == 1,
               "missed games": rel["games"] <= rel["week"] - 3}
    out = {"rows": int(len(test)), "pairs": pw["n"], "systems": {}}
    for s in systems:
        out["systems"][s] = {"mae": round(float((test[s] - test["actual"]).abs().mean()), 4),
                             "pairwise": round(pw[s], 4)}
    for name, m in subsets.items():
        p = bt.pairwise(rel.loc[m], systems)
        out[name] = {"pairs": p["n"], **{s: round(p[s], 4) for s in systems if p[s] is not None}}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--seasons", type=int, nargs="+", default=list(range(2019, 2026)))
    ap.add_argument("--live", type=int, default=None, help="one more held-out season, reported only")
    ap.add_argument("--min-week", type=int, default=4)
    args = ap.parse_args(argv)
    import nflreadpy as nfl
    from nflreadpy.config import update_config
    update_config(cache_mode="filesystem", cache_dir=RESEARCH_CACHE / "nflreadpy",
                  cache_duration=7 * 86400, verbose=False)
    bt = load_script("projection_backtest", "scripts/research/projection_backtest.py")
    ab = load_script("advanced_model_backtest", "scripts/research/advanced_model_backtest.py")
    cw = load_script("returner_backtest", "scripts/research/returner_backtest.py").crosswalk()
    all_seasons = args.seasons + ([args.live] if args.live else [])
    print("history: player-weeks since", FIRST_HISTORY_SEASON)
    weeks = history_weeks(range(FIRST_HISTORY_SEASON, max(all_seasons) + 1), cw)
    births = nfl.load_players().to_pandas()[["gsis_id", "birth_date"]].dropna()
    births["birth_date"] = pd.to_datetime(births["birth_date"], errors="coerce")
    print("building season tables (features from earlier weeks only)")
    tables = {s: ab.season_table(s, cw, bt) for s in all_seasons}
    keep = lambda d: d.loc[(d["week"] >= args.min_week) & d["sleeper"].notna()]  # noqa: E731
    tables = {s: add_history(keep(t), weeks, births) for s, t in tables.items()}
    shipped = A.AdvancedModel.load()
    cols = {p: [c for c in shipped.adv[p].cols if c != "sleeper"] for p in A.POSITIONS}
    systems = ["baseline", "sleeper"] + [f"adv{n}" for n in SETS] + [f"stack{n}" for n in SETS]

    def run(train_seasons, test_season):
        train = pd.concat([tables[s] for s in train_seasons])
        test = tables[test_season].copy()
        for name, extra in SETS.items():
            test[f"adv{name}"] = predict(fit(train, cols, extra, False), test)
            test[f"stack{name}"] = predict(fit(train, cols, extra, True), test)
        return score(test, systems, bt)

    folds = {t: run([s for s in args.seasons if s != t], t) for t in args.seasons}
    for t, f in folds.items():
        print(t, f["pairs"], " ".join(f"{s}={f['systems'][s]['pairwise']:.4f}/{f['systems'][s]['mae']:.3f}"
                                     for s in systems if s.startswith("stack")), flush=True)
    live = run(args.seasons, args.live) if args.live else None
    mean = {s: {m: round(float(np.mean([folds[t]["systems"][s][m] for t in folds])), 4)
                for m in ("mae", "pairwise")} for s in systems}

    def every(kind, name):
        return all(folds[t]["systems"][f"{kind}{name}"]["pairwise"] > folds[t]["systems"][f"{kind}plain"]["pairwise"]
                   and folds[t]["systems"][f"{kind}{name}"]["mae"] < folds[t]["systems"][f"{kind}plain"]["mae"]
                   for t in folds)
    bar = {n: every("stack", n) for n in HIST}
    res = {"written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "seasons": args.seasons, "live": args.live, "sets": SETS, "folds": folds, "mean": mean,
           "live_fold": live, "stack_beats_plain_every_fold": bar,
           "adv_beats_plain_every_fold": {n: every("adv", n) for n in HIST},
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
    folds = res["folds"]
    lines = [f"## Career history backtest ({res['written']})", "",
             f"Season-fold CV {res['seasons'][0]}-{res['seasons'][-1]}, weeks >= 4, pairs among Sleeper >= 5. "
             "Reporting only: nothing here changes the model.", "",
             "| system | pairwise (mean) | MAE (mean) | pairwise folds won vs plain | every fold, both metrics |",
             "|---|---|---|---|---|"]
    for s in systems:
        kind = "stack" if s.startswith("stack") else "adv" if s.startswith("adv") else None
        won = every = ""
        if kind and not s.endswith("plain"):
            won = f"{sum(folds[t]['systems'][s]['pairwise'] > folds[t]['systems'][kind + 'plain']['pairwise'] for t in folds)}/{len(folds)}"
            every = "yes" if (res["stack_beats_plain_every_fold"] if kind == "stack" else res["adv_beats_plain_every_fold"])[s[len(kind):]] else "no"
        lines.append(f"| {s} | {res['mean'][s]['pairwise']:.2%} | {res['mean'][s]['mae']:.3f} | {won} | {every} |")
    if res["live_fold"]:
        lf = res["live_fold"]
        lines += ["", f"Live season {res['live']} (trained on every fold season; {lf['pairs']} pairs, not part of the bar):", "",
                  "| system | pairwise | MAE |", "|---|---|---|"]
        lines += [f"| {s} | {lf['systems'][s]['pairwise']:.2%} | {lf['systems'][s]['mae']:.3f} |" for s in systems]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
