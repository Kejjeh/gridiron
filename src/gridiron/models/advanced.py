"""The advanced-stats projection: the baseline refined by NFL advanced stats.

Evidence and gate. Trained on 2023-2024 and scored on 2025 (out of sample),
this model lifted the start/sit success rate over the full baseline
(docs/research/ADVANCED_STATS_BACKTEST_2025.md); it is registered in
`gridiron.models.validated_signals` as `advanced_v1` (rule #5). The shipped
coefficients (`advanced_weights.json`) were refit on every season the
research covered, with the feature set the out-of-sample test selected.

ONE feature builder. `features_as_of(history, week, ...)` computes every
feature for week `w` from weeks `< w` only, and both the research backtest
(`scripts/research/advanced_model_backtest.py`, one call per week) and the
dashboard (one call for the week it renders) use it — so what was tested is
what runs.

Inputs (public nflverse data, rule #3 — every join on gsis id):
  * expected fantasy points (`ff_opportunity`), scored with the league's
    rules (rule #2) from the expected-stat components;
  * Next Gen Stats (receiving / rushing / passing);
  * snap share, target share, air-yards share, carries (player-weeks);
  * the injury report (teammates Out or Doubtful -> vacated opportunity;
    the player's own final practice participation);
  * the depth chart before kickoff;
  * the schedule (implied team total, opponent).

What it never does: invent a number. When an input is missing the feature is
filled with the training mean (as in training) and the record says which
inputs the model had; when the whole advanced frame is missing the page
keeps the baseline and says so.
"""
from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from gridiron.ids import normalize_id
from gridiron.scoring import fantasy_points
from gridiron.weekly import schedule_index

POSITIONS = ("QB", "RB", "WR", "TE")
WEIGHTS_PATH = Path(__file__).with_name("advanced_weights.json")
NAME = "advanced_v1"
#: What the page serves for a skill player whose pre-kickoff Sleeper number
#: is in: the stack (ours + Sleeper, `stack_form`) on the mean scale
#: (`AdvancedContext.stacked_mean`). Season-fold CV 2019-2025 puts it ahead
#: of `advanced_v1` alone on start/sit AND error in every held-out season
#: (docs/research/STACK_SERVING.md). Without that
#: number the page keeps `advanced_v1`; kickers and defenses stay on it too
#: (their stack added nothing: `k_def_evidence`).
STACK_NAME = "stack_v1"
#: Sleeper revises its number through the week as news lands. A shadow fetched
#: longer ago than this is not a current outside opinion, so the page keeps
#: `advanced_v1` for everyone and says so, rather than stacking stale news.
STACK_SHADOW_MAX_AGE_HOURS = 36.0
#: A fresh Sleeper feed that does not list a skill player is the strongest
#: timely availability signal the page has: in 2026 weeks 4-5, 23 of 24 such
#: players projected at 5+ did not play, and in 2019-2025 only 23 of 18,284
#: player-weeks that DID play were missing from the feed (none since 2021).
#: The page abstains on them rather than invent a number either way (rule
#: #11): never 0, never the model's 9. A feed thinner than this many players
#: at a position is treated as incomplete, and nobody at that position is
#: judged by it.
FEED_MIN_PER_POSITION = 20

#: ff_opportunity expected-stat column -> nflverse column fantasy_points reads.
XFP_MAP = {
    "receptions_exp": "receptions", "rec_yards_gained_exp": "receiving_yards",
    "rec_touchdown_exp": "receiving_tds", "rush_yards_gained_exp": "rushing_yards",
    "rush_touchdown_exp": "rushing_tds", "pass_yards_gained_exp": "passing_yards",
    "pass_touchdown_exp": "passing_tds", "pass_interception_exp": "passing_interceptions",
    "rec_two_point_conv_exp": "receiving_2pt_conversions",
    "rush_two_point_conv_exp": "rushing_2pt_conversions",
    "pass_two_point_conv_exp": "passing_2pt_conversions",
}

NGS_COLUMNS = {"receiving": {"avg_separation": "ngs_sep",
                             "avg_yac_above_expectation": "ngs_yacoe",
                             "avg_intended_air_yards": "ngs_adot",
                             "percent_share_of_intended_air_yards": "ngs_iay_share",
                             "avg_cushion": "ngs_cushion"},
               "rushing": {"rush_yards_over_expected_per_att": "ngs_ryoe",
                           "percent_attempts_gte_eight_defenders": "ngs_box8",
                           "efficiency": "ngs_rush_eff"},
               "passing": {"completion_percentage_above_expectation": "ngs_cpoe",
                           "avg_time_to_throw": "ngs_ttt",
                           "aggressiveness": "ngs_aggr"}}
NGS_ALL = tuple(c for cols in NGS_COLUMNS.values() for c in cols.values())

#: Every feature `features_as_of` produces, before the caller adds the two
#: projection-side columns (`baseline`, `ppg_to_date`) and, for the stack,
#: `sleeper`.
#: The role-change block: the player's LAST game against his trailing
#: average, his share of his team's position-group opportunities in the
#: team's last game, and the volume of teammates who have gone missing from
#: the box score (an IR stash never appears on the weekly injury report, so
#: `vacated_pickup` — Out/Doubtful this week — goes quiet the week after a
#: season-ending injury while the beneficiary's role is already real).
#: Each is a fast opportunity read (rule #6); the ridge decides its weight.
ROLE_FEATURES = ("xfp_last", "opp_last", "snap_last", "opp_share_last", "opp_jump",
                 "snap_jump", "absent_pickup", "reserve_pickup", "xfp_ewm", "opp_ewm",
                 "snap_ewm")
#: Recency weight of the exponentially weighted averages: the last game
#: counts 1, the one before 1/2, then 1/4 ...
EWM_HALFLIFE = 1.0
#: Weekly-roster statuses that mean "not playing for weeks": injured
#: reserve (which covers PUP and NFI once the season starts) and the exempt
#: list. INA is the game-day inactive list — known 90 minutes before kickoff,
#: never a feature.
RESERVE_STATUSES = ("RES", "EXE")
#: The expansion blocks (docs/research/FEATURE_EXPANSION.md), each a
#: candidate until it beats the shipped set out of sample:
#:   xtd / xfp_share  expected touchdowns and the player's share of his team's
#:                    expected points (role, from ff_opportunity);
#:   epa_pg           EPA per game, season (efficiency, slow — rule #6);
#:   ngs_*            more Next Gen Stats: depth of target, share of intended
#:                    air yards, cushion, stacked boxes, rushing efficiency,
#:                    time to throw, aggressiveness;
#:   spread / wind / temp   the posted line and the forecast;
#:   team_*           the offense's plays, pass rate and EPA per game (last 3);
#:   pfr_*            Pro Football Reference: drops, yards before and after
#:                    contact, pressure and bad-throw rates (season).
#:   routes_* / tprr    routes run (dropbacks the player was on the field for,
#:                      nflverse participation x play-by-play), his share of the
#:                      team's, and targets per route (efficiency, slow).
ROUTE_FEATURES = ("routes_l3", "route_share_l3", "routes_last", "tprr_season")
EXPANSION_FEATURES = (*ROUTE_FEATURES, "xtd_l3", "xtd_season", "xfp_share_l3", "epa_pg",
                      "ngs_adot", "ngs_iay_share", "ngs_cushion", "ngs_box8", "ngs_rush_eff",
                      "ngs_ttt", "ngs_aggr", "spread", "wind", "temp",
                      "team_plays_l3", "team_pass_rate_l3", "team_epa_l3",
                      "pfr_drop_pct", "pfr_ybc", "pfr_yac", "pfr_pressure_pct",
                      "pfr_bad_throw_pct")
FEATURE_COLUMNS = ("xfp_l3", "xfp_season", "fpoe_season", "snap_l3", "tgt_share_l3",
                   "ay_share_l3", "carries_l3", "opp_l3", "ngs_sep", "ngs_yacoe",
                   "ngs_ryoe", "ngs_cpoe", "implied", "def_allowed", "vacated_pickup",
                   "practice_dnp", "practice_limited", "questionable", "depth_rank",
                   *ROLE_FEATURES, *EXPANSION_FEATURES)


# ------------------------------------------------------------------ inputs

XFP_COLUMNS = ("xfp", "xtd", "xfp_share")


def xfp_from_ff_opportunity(ff: pd.DataFrame | None) -> pd.DataFrame:
    """(gsis_id, week, xfp, xtd, xfp_share): expected league points per
    player-week, expected touchdowns, and the player's share of his team's
    expected fantasy points that week (nflverse's own scale; a ratio)."""
    cols = ["gsis_id", "week", *XFP_COLUMNS]
    if ff is None or len(ff) == 0:
        return pd.DataFrame(columns=cols)
    rows = []
    for r in ff.to_dict("records"):
        line = {col: float(r.get(k) or 0.0) for k, col in XFP_MAP.items()
                if r.get(k) == r.get(k)}
        num = lambda k: float(r.get(k) or 0.0) if r.get(k) == r.get(k) else 0.0  # noqa: E731
        team = num("total_fantasy_points_exp_team")
        rows.append({"gsis_id": normalize_id(r.get("player_id")),
                     "week": int(r["week"]), "xfp": fantasy_points(line),
                     "xtd": num("rec_touchdown_exp") + num("rush_touchdown_exp")
                     + num("pass_touchdown_exp"),
                     "xfp_share": (num("total_fantasy_points_exp") / team) if team > 0 else np.nan})
    out = pd.DataFrame(rows)
    out = out.loc[out["gsis_id"] != ""]
    g = out.groupby(["gsis_id", "week"], as_index=False)
    return g.agg(xfp=("xfp", "sum"), xtd=("xtd", "sum"), xfp_share=("xfp_share", "sum"))[cols]


def ngs_from_nextgen(frames: Mapping[str, pd.DataFrame | None]) -> pd.DataFrame:
    """(gsis_id, week, ngs_*) from the three Next Gen Stats frames."""
    out = None
    for kind, cols in NGS_COLUMNS.items():
        d = frames.get(kind)
        if d is None or len(d) == 0:
            continue
        d = d.loc[(d["week"] > 0) & (d.get("season_type", "REG") == "REG")]
        keep = {c: n for c, n in cols.items() if c in d.columns}
        d = d[["player_gsis_id", "week", *keep]].rename(
            columns={"player_gsis_id": "gsis_id", **keep})
        d["gsis_id"] = d["gsis_id"].map(normalize_id)
        out = d if out is None else out.merge(d, on=["gsis_id", "week"], how="outer")
    if out is None:
        return pd.DataFrame(columns=["gsis_id", "week"])
    return out.groupby(["gsis_id", "week"], as_index=False).mean(numeric_only=True)


def depth_from_charts(charts: pd.DataFrame | None, schedule: pd.DataFrame | None
                      ) -> pd.DataFrame:
    """(week, gsis_id, depth_rank): 1 = first on the depth chart at the
    player's offensive position, as published BEFORE that week's first
    kickoff. Handles both nflverse layouts (weekly `depth_team` through 2024,
    timestamped `dt` snapshots from 2025)."""
    cols = ["week", "gsis_id", "depth_rank"]
    if charts is None or len(charts) == 0:
        return pd.DataFrame(columns=cols)
    if "depth_team" in charts.columns:                       # weekly layout
        d = charts.loc[charts.get("formation", "Offense") == "Offense"]
        d = d.loc[d["depth_position"].isin(POSITIONS) & d["week"].notna()]
        d = d.assign(depth_rank=pd.to_numeric(d["depth_team"], errors="coerce"),
                     gsis_id=d["gsis_id"].map(normalize_id), week=d["week"].astype(int))
        return d.groupby(["week", "gsis_id"], as_index=False)["depth_rank"].min()
    if schedule is None or "dt" not in charts.columns:
        return pd.DataFrame(columns=cols)
    d = charts.loc[charts["pos_abb"].isin(POSITIONS)].copy()
    d["when"] = pd.to_datetime(d["dt"], utc=True)
    s = _regular(schedule, "game_type")
    first = pd.to_datetime(s["gameday"], utc=True).groupby(s["week"]).min()
    out = []
    for week, kickoff in first.items():
        snap = d.loc[d["when"] < kickoff]
        if len(snap) == 0:
            continue
        latest = snap.loc[snap["when"] == snap.groupby("team")["when"].transform("max")]
        g = latest.groupby("gsis_id", as_index=False)["pos_rank"].min()
        out.append(g.assign(week=int(week)).rename(columns={"pos_rank": "depth_rank"}))
    if not out:
        return pd.DataFrame(columns=cols)
    res = pd.concat(out)
    res["gsis_id"] = res["gsis_id"].map(normalize_id)
    return res[cols]


def practice_from_injuries(injuries: pd.DataFrame | None) -> pd.DataFrame:
    """(week, gsis_id, team, status flags) from the final weekly report."""
    cols = ["week", "gsis_id", "team", "practice_dnp", "practice_limited",
            "questionable", "out"]
    if injuries is None or len(injuries) == 0:
        return pd.DataFrame(columns=cols)
    d = injuries.loc[injuries["position"].isin(POSITIONS)].copy()
    prac = d["practice_status"].fillna("").str.lower()
    rep = d["report_status"].fillna("")
    return pd.DataFrame({
        "week": d["week"].astype(int), "gsis_id": d["gsis_id"].map(normalize_id),
        "team": d["team"].astype(str),
        "practice_dnp": prac.eq("did not participate in practice").astype(float),
        "practice_limited": prac.eq("limited participation in practice").astype(float),
        "questionable": rep.eq("Questionable").astype(float),
        "out": rep.isin(["Out", "Doubtful"]).astype(float)})


def offense_history(team_stats: pd.DataFrame | None) -> pd.DataFrame:
    """(team, week, plays, pass_rate, off_epa): the offense's volume and
    efficiency per game, from nflverse team-weekly stats."""
    cols = ["team", "week", "plays", "pass_rate", "off_epa"]
    if team_stats is None or len(team_stats) == 0:
        return pd.DataFrame(columns=cols)
    t = _regular(team_stats, "season_type")
    unknown = pd.Series(np.nan, index=t.index)
    num = lambda c: pd.to_numeric(t[c], errors="coerce") if c in t else unknown  # noqa: E731
    att, car = num("attempts"), num("carries")
    plays = att + car                        # NaN when either is unknown (rule #11)
    return pd.DataFrame({"team": t["team"].astype(str), "week": t["week"].astype(int),
                         "plays": plays, "pass_rate": (att / plays.where(plays > 0)),
                         "off_epa": num("passing_epa") + num("rushing_epa")})[cols]


PFR_COLUMNS = {"rec": {"receiving_drop_pct": "pfr_drop_pct"},
               "rush": {"rushing_yards_before_contact_avg": "pfr_ybc",
                        "rushing_yards_after_contact_avg": "pfr_yac"},
               "pass": {"times_pressured_pct": "pfr_pressure_pct",
                        "passing_bad_throw_pct": "pfr_bad_throw_pct"}}


def pfr_from_advstats(frames: Mapping[str, pd.DataFrame | None]) -> pd.DataFrame:
    """(pfr_id, week, pfr_*) from the three PFR advanced-stat frames. Keyed
    by PFR id — the crosswalk's gsis->pfr edge joins it (rule #3)."""
    out = None
    for kind, cols in PFR_COLUMNS.items():
        d = frames.get(kind)
        if d is None or len(d) == 0 or "pfr_player_id" not in d:
            continue
        d = _regular(d, "game_type")
        keep = {c: n for c, n in cols.items() if c in d.columns}
        d = d[["pfr_player_id", "week", *keep]].rename(columns={"pfr_player_id": "pfr_id", **keep})
        d["pfr_id"] = d["pfr_id"].map(normalize_id)
        d["week"] = d["week"].astype(int)
        for n in keep.values():
            d[n] = pd.to_numeric(d[n], errors="coerce")
        out = d if out is None else out.merge(d, on=["pfr_id", "week"], how="outer")
    if out is None:
        return pd.DataFrame(columns=["pfr_id", "week"])
    return out.loc[out["pfr_id"] != ""].groupby(["pfr_id", "week"], as_index=False).mean(numeric_only=True)


def routes_from_participation(participation: pd.DataFrame | None,
                              pbp: pd.DataFrame | None) -> pd.DataFrame:
    """(gsis_id, week, routes, team_routes, route_share): dropbacks the player
    was on the field for, per game. Participation lists the offense's players
    per play (gsis ids); play-by-play says which plays were dropbacks and the
    week. Regular season only; a game missing from either source is absent,
    never 0."""
    cols = ["gsis_id", "week", "routes", "team_routes", "route_share"]
    if participation is None or pbp is None or len(participation) == 0 or len(pbp) == 0:
        return pd.DataFrame(columns=cols)
    gid_col = "nflverse_game_id" if "nflverse_game_id" in participation else "game_id"
    plays = _regular(pbp, "season_type")
    plays = plays.loc[plays["qb_dropback"] == 1, ["game_id", "play_id", "week", "posteam"]]
    part = participation.loc[participation["offense_players"].notna(),
                             [gid_col, "play_id", "offense_players"]]
    m = plays.merge(part, left_on=["game_id", "play_id"], right_on=[gid_col, "play_id"], how="inner")
    if len(m) == 0:
        return pd.DataFrame(columns=cols)
    team = m.groupby(["posteam", "week"]).size().rename("team_routes")
    ex = m.assign(gsis_id=m["offense_players"].str.split(";")).explode("gsis_id")
    ex["gsis_id"] = ex["gsis_id"].map(normalize_id)
    ex = ex.loc[ex["gsis_id"] != ""]
    out = (ex.groupby(["gsis_id", "week", "posteam"]).size().rename("routes").reset_index()
           .merge(team.reset_index(), on=["posteam", "week"], how="left"))
    out["route_share"] = out["routes"] / out["team_routes"].where(out["team_routes"] > 0)
    out = out.sort_values("routes", ascending=False).drop_duplicates(["gsis_id", "week"])
    out["week"] = out["week"].astype(int)
    return out[cols]


def history_frame(weeks: pd.DataFrame, xfp: pd.DataFrame, ngs: pd.DataFrame,
                  pfr: pd.DataFrame | None = None,
                  routes: pd.DataFrame | None = None) -> pd.DataFrame:
    """Scored player-weeks (`gridiron.usage.player_weeks`) + expected points
    + NGS (+ PFR through the player's pfr id), one row per player-week that
    has a stat line."""
    cols = ["gsis_id", "week", "team", "opponent_team", "position", "league_points",
            "offense_pct", "target_share", "air_yards_share", "carries", "targets",
            "receiving_epa", "rushing_epa", "passing_epa", "pfr_id"]
    h = weeks[[c for c in cols if c in weeks.columns]].copy()
    for c in cols:
        if c not in h.columns:
            h[c] = np.nan
    h["gsis_id"] = h["gsis_id"].map(normalize_id)
    h["opps"] = h["carries"].fillna(0) + h["targets"].fillna(0)
    h["epa"] = (pd.to_numeric(h["receiving_epa"], errors="coerce").fillna(0)
                + pd.to_numeric(h["rushing_epa"], errors="coerce").fillna(0)
                + pd.to_numeric(h["passing_epa"], errors="coerce").fillna(0))
    h = h.merge(xfp, on=["gsis_id", "week"], how="left")
    h = h.merge(ngs, on=["gsis_id", "week"], how="left")
    if pfr is not None and len(pfr) and "pfr_id" in pfr:
        h["pfr_id"] = h["pfr_id"].fillna("").astype(str)
        h = h.merge(pfr, on=["pfr_id", "week"], how="left")
    if routes is not None and len(routes):
        h = h.merge(routes[["gsis_id", "week", "routes", "route_share"]], on=["gsis_id", "week"],
                    how="left")
    for c in (*NGS_ALL, *XFP_COLUMNS, *(n for v in PFR_COLUMNS.values() for n in v.values()),
              "routes", "route_share"):
        if c not in h.columns:
            h[c] = np.nan
    h["fpoe"] = h["league_points"] - h["xfp"]
    return h.loc[h["position"].isin(POSITIONS)]


# ---------------------------------------------------------------- features

def features_as_of(history: pd.DataFrame, week: int, *,
                   schedule: pd.DataFrame | None = None,
                   practice: pd.DataFrame | None = None,
                   depth: pd.DataFrame | None = None,
                   teams: Mapping[str, str] | None = None,
                   reserve: pd.DataFrame | None = None,
                   offense: pd.DataFrame | None = None) -> pd.DataFrame:
    """Every feature for `week`, from history before `week` only; one row
    per gsis id that has at least one earlier game. `teams` (gsis -> team)
    overrides the last team seen in history (a trade the box scores have not
    caught up with). `reserve` (week, gsis_id: players on a reserve list,
    `reserve_from_rosters`) is read at the latest week it covers up to
    `week` — a reserve stint persists, so the last known status stands.
    `offense` (team, week, plays, pass_rate, off_epa: `offense_history`)
    feeds the team block."""
    past = history.loc[history["week"] < int(week)].sort_values("week")
    if len(past) == 0:
        return pd.DataFrame(columns=["gsis_id", "position", "team", *FEATURE_COLUMNS])
    g = past.groupby("gsis_id")
    last3 = past.groupby("gsis_id").tail(3).groupby("gsis_id")
    f = pd.DataFrame({
        "position": g["position"].last(), "team": g["team"].last(),
        "xfp_l3": last3["xfp"].mean(), "xfp_season": g["xfp"].mean(),
        "fpoe_season": g["fpoe"].mean(), "snap_l3": last3["offense_pct"].mean(),
        "tgt_share_l3": last3["target_share"].mean(),
        "ay_share_l3": last3["air_yards_share"].mean(),
        "carries_l3": last3["carries"].mean(), "opp_l3": last3["opps"].mean(),
        "ngs_sep": g["ngs_sep"].mean(), "ngs_yacoe": g["ngs_yacoe"].mean(),
        "ngs_ryoe": g["ngs_ryoe"].mean(), "ngs_cpoe": g["ngs_cpoe"].mean(),
        "routes_l3": last3["routes"].mean(), "route_share_l3": last3["route_share"].mean(),
        "routes_last": g["routes"].last(),
        "tprr_season": g["targets"].sum() / g["routes"].sum().where(g["routes"].sum() > 0),
        "xtd_l3": last3["xtd"].mean(), "xtd_season": g["xtd"].mean(),
        "xfp_share_l3": last3["xfp_share"].mean(), "epa_pg": g["epa"].mean(),
        **{c: g[c].mean() for c in ("ngs_adot", "ngs_iay_share", "ngs_cushion", "ngs_box8",
                                    "ngs_rush_eff", "ngs_ttt", "ngs_aggr")},
        **{n: g[n].mean() for v in PFR_COLUMNS.values() for n in v.values()}})
    f.index.name = "gsis_id"
    f = f.reset_index()
    if teams:
        f["team"] = [teams.get(gid) or t for gid, t in zip(f["gsis_id"], f["team"])]

    games = schedule_index(schedule, int(week)) if schedule is not None else {}
    f["implied"] = [getattr(games.get(str(t)), "implied_total", None) for t in f["team"]]
    f["implied"] = pd.to_numeric(f["implied"], errors="coerce")
    sctx = schedule_context(schedule, int(week))
    for k in ("spread", "wind", "temp"):
        f[k] = pd.to_numeric([sctx.get(str(t), {}).get(k, np.nan) for t in f["team"]],
                             errors="coerce")
    if offense is not None and len(offense):
        o3 = (offense.loc[offense["week"] < int(week)].sort_values("week")
              .groupby("team").tail(3).groupby("team"))
        plays, rate, epa = o3["plays"].mean(), o3["pass_rate"].mean(), o3["off_epa"].mean()
    else:
        plays = rate = epa = pd.Series(dtype=float)
    f["team_plays_l3"] = [plays.get(str(t), np.nan) for t in f["team"]]
    f["team_pass_rate_l3"] = [rate.get(str(t), np.nan) for t in f["team"]]
    f["team_epa_l3"] = [epa.get(str(t), np.nan) for t in f["team"]]
    opponent = _opponents(schedule, int(week))
    per = (past.groupby(["opponent_team", "position", "week"])["league_points"].sum()
           .reset_index())
    allowed = per.groupby(["opponent_team", "position"])["league_points"].mean()
    league = per.groupby("position")["league_points"].mean()
    f["def_allowed"] = [
        (allowed.get((opponent.get(str(t)), p), np.nan) - league.get(p, np.nan))
        if opponent.get(str(t)) else np.nan for t, p in zip(f["team"], f["position"])]

    prac = practice.loc[practice["week"] == int(week)] if practice is not None and len(practice) else None
    reported = prac is not None and len(prac) > 0
    flags = (prac.groupby("gsis_id")[["practice_dnp", "practice_limited", "questionable"]].max()
             if reported else pd.DataFrame())
    # No report for the week at all (a build before Friday, a source that is
    # down) is UNKNOWN, not "nobody is hurt": the flags and the vacated
    # volume are NaN and the ridge fills them like any missing input. A
    # player absent from a report that exists has no designation: 0.
    for c in ("practice_dnp", "practice_limited", "questionable"):
        f[c] = [float(flags[c].get(gid, 0.0)) if reported else np.nan for gid in f["gsis_id"]]
    out_ids = set(prac.loc[prac["out"] > 0, "gsis_id"]) if reported else set()
    freed: dict[str, float] = {}
    for gid, team, opp3 in zip(f["gsis_id"], f["team"], f["opp_l3"]):
        if gid in out_ids and opp3 == opp3:
            freed[str(team)] = freed.get(str(team), 0.0) + float(opp3)
    active = f.loc[~f["gsis_id"].isin(out_ids)]
    team_total = active.groupby("team")["opp_l3"].sum()
    f["vacated_pickup"] = [
        np.nan if not reported else
        0.0 if gid in out_ids or not team_total.get(t) else
        freed.get(str(t), 0.0) * (float(o) if o == o else 0.0) / float(team_total.get(t))
        for gid, t, o in zip(f["gsis_id"], f["team"], f["opp_l3"])]

    dep = depth.loc[depth["week"] == int(week)].set_index("gsis_id")["depth_rank"] \
        if depth is not None and len(depth) else pd.Series(dtype=float)
    f["depth_rank"] = [dep.get(gid, np.nan) for gid in f["gsis_id"]]
    quest = set(prac.loc[prac["questionable"] > 0, "gsis_id"]) if prac is not None else set()
    return f.merge(role_features(past, out_ids | quest, reserve_ids(reserve, int(week))),
                   on="gsis_id", how="left")


def reserve_from_rosters(rosters: pd.DataFrame | None) -> pd.DataFrame:
    """(week, gsis_id) of every player on a reserve list that week, from the
    nflverse weekly rosters (`RESERVE_STATUSES`). Skill positions only."""
    cols = ["week", "gsis_id"]
    if rosters is None or len(rosters) == 0 or "status" not in rosters:
        return pd.DataFrame(columns=cols)
    r = _regular(rosters, "game_type")
    r = r.loc[r["status"].isin(RESERVE_STATUSES) & r["position"].isin(POSITIONS)
              & r["week"].notna() & r["gsis_id"].notna()]
    out = pd.DataFrame({"week": r["week"].astype(int), "gsis_id": r["gsis_id"].map(normalize_id)})
    return out.loc[out["gsis_id"] != ""].drop_duplicates()[cols]


def reserve_ids(reserve: pd.DataFrame | None, week: int) -> set[str] | None:
    """Who is on a reserve list as of `week`: the latest roster week at or
    before it. None when the frame covers nothing that early (then the
    feature is unknown, not 0)."""
    if reserve is None or len(reserve) == 0:
        return None
    known = reserve.loc[reserve["week"] <= int(week), "week"]
    if len(known) == 0:
        return None
    latest = int(known.max())
    return {str(g) for g in reserve.loc[reserve["week"] == latest, "gsis_id"]}


def role_features(past: pd.DataFrame, maybe_back: set[str] = frozenset(),
                  on_reserve: set[str] | None = None) -> pd.DataFrame:
    """The role-change block from the box scores before the week (`past`,
    sorted by week; see `ROLE_FEATURES`). A teammate counts as ABSENT when he
    played for the team earlier this season, has no stat line in the team's
    most recent game, and is not in `maybe_back` (this week's report: Out or
    Doubtful is already `vacated_pickup`; Questionable may play — rule #11,
    neither is priced as missing here). His per-game opportunities are
    handed to the players who DID play the team's last game, by their share
    of that game. `on_reserve` (gsis ids on a reserve list this week, or
    None when unknown) drives `reserve_pickup` the same way — the confirmed
    version of the same fact."""
    past = past.reset_index(drop=True)
    last_rows = past.groupby("gsis_id").tail(1)
    last = last_rows.set_index("gsis_id")
    prev = past.drop(last_rows.index).groupby("gsis_id").tail(3).groupby("gsis_id")
    f = pd.DataFrame({"xfp_last": last["xfp"], "opp_last": last["opps"],
                      "snap_last": last["offense_pct"],
                      "opp_jump": last["opps"] - prev["opps"].mean(),
                      "snap_jump": last["offense_pct"] - prev["offense_pct"].mean()})
    team_last = past.groupby("team")["week"].max()
    game = past.loc[past["week"] == past["team"].map(team_last)]
    total = game.groupby(["team", "position"])["opps"].transform("sum")
    share = (game["opps"] / total.where(total > 0)).groupby(game["gsis_id"]).first()
    f["opp_share_last"] = share.reindex(f.index).fillna(0.0)   # not in the last game: 0
    seen = pd.DataFrame({"team": last["team"], "position": last["position"],
                         "opp_pg": past.groupby("gsis_id")["opps"].mean(),
                         "last_week": last["week"]})
    absent = seen.loc[(seen["last_week"] < seen["team"].map(team_last))
                      & ~seen.index.isin(list(maybe_back))]
    freed = absent.groupby(["team", "position"])["opp_pg"].sum()
    f["absent_pickup"] = [
        float(freed.get((t, p), 0.0)) * float(s) for t, p, s in
        zip(last["team"], last["position"], f["opp_share_last"])]
    if on_reserve is None:
        f["reserve_pickup"] = np.nan
    else:
        held = seen.loc[seen.index.isin(list(on_reserve))].groupby(["team", "position"])["opp_pg"].sum()
        f["reserve_pickup"] = [
            0.0 if g in on_reserve else float(held.get((t, p), 0.0)) * float(s) for g, t, p, s in
            zip(f.index, last["team"], last["position"], f["opp_share_last"])]
    g = past.groupby("gsis_id")
    for col, name in (("xfp", "xfp_ewm"), ("opps", "opp_ewm"), ("offense_pct", "snap_ewm")):
        f[name] = g[col].apply(lambda v: v.ewm(halflife=EWM_HALFLIFE, ignore_na=True).mean().iloc[-1])
    f.index.name = "gsis_id"
    return f.reset_index()


def _opponents(schedule: pd.DataFrame | None, week: int) -> dict[str, str]:
    if schedule is None or len(schedule) == 0:
        return {}
    s = schedule.loc[(schedule["week"] == week)
                     & (schedule.get("game_type", "REG") == "REG")]
    out = {}
    for home, away in zip(s["home_team"], s["away_team"]):
        out[str(home)], out[str(away)] = str(away), str(home)
    return out


# ------------------------------------------------------------------- model

@dataclass(frozen=True)
class Ridge:
    """A standardised ridge regression, serialisable to JSON."""

    cols: tuple[str, ...]
    fill: tuple[float, ...]
    mu: tuple[float, ...]
    sd: tuple[float, ...]
    beta: tuple[float, ...]            # intercept first

    @classmethod
    def fit(cls, df: pd.DataFrame, y: pd.Series, cols: Sequence[str],
            lam: float = 5.0) -> "Ridge":
        x = df[list(cols)].astype("float64")
        fill = x.mean().fillna(0.0)
        x = x.fillna(fill)
        mu, sd = x.mean(), x.std().replace(0, 1.0).fillna(1.0)
        z = ((x - mu) / sd).to_numpy()
        z1 = np.hstack([np.ones((len(z), 1)), z])
        pen = lam * np.eye(z1.shape[1])
        pen[0, 0] = 0.0
        beta = np.linalg.solve(z1.T @ z1 + pen, z1.T @ y.to_numpy(dtype="float64"))
        return cls(tuple(cols), tuple(fill), tuple(mu), tuple(sd), tuple(float(b) for b in beta))

    def predict_row(self, row: Mapping[str, object]) -> float:
        acc = self.beta[0]
        for c, fill, mu, sd, b in zip(self.cols, self.fill, self.mu, self.sd, self.beta[1:]):
            v = row.get(c)
            try:
                v = float(v)
            except (TypeError, ValueError):
                v = fill
            if math.isnan(v):
                v = fill
            acc += b * (v - mu) / sd
        return float(acc)

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        return np.array([self.predict_row(r) for r in df.to_dict("records")])

    def to_json(self) -> dict:
        return {"cols": list(self.cols), "fill": list(self.fill), "mu": list(self.mu),
                "sd": list(self.sd), "beta": list(self.beta)}

    @classmethod
    def from_json(cls, blob: Mapping[str, Sequence]) -> "Ridge":
        return cls(*(tuple(blob[k]) for k in ("cols", "fill", "mu", "sd", "beta")))


@dataclass(frozen=True)
class AdvancedModel:
    """Per-position `adv` (no outside projection) and `stack` (+ Sleeper)."""

    adv: Mapping[str, Ridge]
    stack: Mapping[str, Ridge]
    meta: Mapping[str, object]

    @classmethod
    def load(cls, path: Path = WEIGHTS_PATH) -> "AdvancedModel | None":
        try:
            blob = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            import sys
            print(f"[advanced] coefficients not read from {path}: {type(exc).__name__}: {exc}",
                  file=sys.stderr)
            return None
        return cls({p: Ridge.from_json(v) for p, v in blob["adv"].items()},
                   {p: Ridge.from_json(v) for p, v in blob["stack"].items()},
                   blob.get("meta", {}))

    def save(self, path: Path = WEIGHTS_PATH) -> None:
        Path(path).write_text(json.dumps({
            "meta": dict(self.meta),
            "adv": {p: r.to_json() for p, r in self.adv.items()},
            "stack": {p: r.to_json() for p, r in self.stack.items()}}, indent=1),
            encoding="utf-8")

    def predict(self, position: str, row: Mapping[str, object], *,
                stacked: bool = False) -> float | None:
        model = (self.stack if stacked else self.adv).get(str(position))
        if model is None or (stacked and row.get("sleeper") is None):
            return None
        return max(0.0, model.predict_row(row))


# ------------------------------------------------------------ live inputs

#: Where the pull step keeps the model's inputs, beside the season cache.
#: Outside the manifest on purpose: they refine the projection and gate
#: nothing; when they are missing the page keeps the baseline and says so.
INPUT_DIR = "model_inputs"
INPUT_META = "meta.json"
INPUT_REFRESH_HOURS = 6.0
#: Inputs older than this drive nothing: the page keeps the baseline and
#: says how old they are. The ingest manifest's freshness gate never sees
#: this folder (it is outside the manifest), so the limit lives here.
MAX_INPUT_AGE_DAYS = 10


#: Inputs nothing reads for a number yet (docs/research/FEATURE_EXPANSION.md):
#: PFR advanced stats, play-by-play and participation (routes). Fetched only
#: when asked — play-by-play is tens of MB and participation is published
#: for finished seasons only, so a live build must never depend on them.
EXPANSION_LOADERS = ("pfr_rec", "pfr_rush", "pfr_pass", "participation", "pbp")
#: Inputs the page's number does not depend on: when one is down the others
#: are still written and the page says nothing is missing. A CORE input
#: (expected points, Next Gen Stats, depth charts, schedules, team stats)
#: failing fails the refresh instead, so the page keeps the baseline and says
#: why rather than modelling on training means.
OPTIONAL_LOADERS = ("rosters", "prior_stats", *EXPANSION_LOADERS)


def fetch_inputs(season: int, *, loaders=None, expansion: bool = False,
                 log=None) -> dict[str, pd.DataFrame]:
    """Download and normalise the advanced inputs for one season. `loaders`
    (for tests) maps name -> zero-arg callable returning pandas. An
    `OPTIONAL_LOADERS` source that is down or not yet published leaves its
    input empty (unknown, never 0) and the others intact — `log` (a callable
    taking a string) hears which; a core source failing raises. `expansion`
    adds `EXPANSION_LOADERS`."""
    if loaders is None:
        import nflreadpy as nfl
        loaders = {
            "ff_opportunity": lambda: nfl.load_ff_opportunity(
                [season], stat_type="weekly").to_pandas(),
            **{f"ngs_{k}": (lambda k=k: nfl.load_nextgen_stats(
                [season], stat_type=k).to_pandas()) for k in NGS_COLUMNS},
            "depth_charts": lambda: nfl.load_depth_charts([season]).to_pandas(),
            "schedules": lambda: nfl.load_schedules([season]).to_pandas(),
            "team_stats": lambda: nfl.load_team_stats([season],
                                                      summary_level="week").to_pandas(),
            "rosters": lambda: nfl.load_rosters_weekly([season]).to_pandas(),
            # LAST season's box scores: the evidence for a player with no game
            # yet this season (`gridiron.returners`). Final, small (<1 MB).
            "prior_stats": lambda: nfl.load_player_stats(
                [season - 1], summary_level="week").to_pandas(),
            **{f"pfr_{k}": (lambda k=k: nfl.load_pfr_advstats(
                [season], stat_type=k, summary_level="week").to_pandas()) for k in PFR_COLUMNS},
            "participation": lambda: nfl.load_participation([season]).to_pandas(),
            "pbp": lambda: nfl.load_pbp([season]).to_pandas(),
        }
        if not expansion:
            loaders = {k: v for k, v in loaders.items() if k not in EXPANSION_LOADERS}
    raw: dict[str, pd.DataFrame | None] = {}
    for name, fn in loaders.items():
        if name not in OPTIONAL_LOADERS:
            raw[name] = fn()
            continue
        try:
            raw[name] = fn()
        except Exception as exc:                                  # noqa: BLE001
            raw[name] = None
            if log is not None:
                log(f"model input {name} unavailable: {type(exc).__name__}: {exc}")
    return {"xfp": xfp_from_ff_opportunity(raw.get("ff_opportunity")),
            "ngs": ngs_from_nextgen({k: raw.get(f"ngs_{k}") for k in NGS_COLUMNS}),
            "depth": depth_from_charts(raw.get("depth_charts"), raw.get("schedules")),
            "defense": defense_history(raw.get("team_stats"), raw.get("schedules")),
            "reserve": reserve_from_rosters(raw.get("rosters")),
            "offense": offense_history(raw.get("team_stats")),
            "pfr": pfr_from_advstats({k: raw.get(f"pfr_{k}") for k in PFR_COLUMNS}),
            "routes": routes_from_participation(raw.get("participation"), raw.get("pbp")),
            "prior_weekly": prior_weekly_frame(raw.get("prior_stats"))}


def prior_weekly_frame(raw: pd.DataFrame | None) -> pd.DataFrame:
    """Last season's regular-season box scores, as nflverse publishes them
    (scored downstream by `gridiron.scoring`, rule #2). Empty when the
    source was down: no prior season is UNKNOWN, never zero."""
    if raw is None or len(raw) == 0:
        return pd.DataFrame(columns=["player_id", "week"])
    out = raw.loc[raw["season_type"] == "REG"].copy() if "season_type" in raw else raw.copy()
    return out.reset_index(drop=True)


#: Inputs that cannot change once published (last season is final): an
#: empty refresh — the optional loader failed — never replaces a good copy.
KEEP_LAST_GOOD = ("prior_weekly",)


def write_inputs(directory: Path, season: int, frames: Mapping[str, pd.DataFrame],
                 now) -> Path:
    folder = Path(directory) / INPUT_DIR
    folder.mkdir(parents=True, exist_ok=True)
    frames = dict(frames)
    for name in KEEP_LAST_GOOD:
        path = folder / f"{name}.parquet"
        if name in frames and len(frames[name]) == 0 and path.exists():
            try:
                kept = pd.read_parquet(path)
            except (OSError, ValueError):
                continue
            if len(kept):
                frames[name] = kept
    for name, df in frames.items():
        tmp = folder / f"{name}.parquet.part"
        df.to_parquet(tmp, index=False)
        tmp.replace(folder / f"{name}.parquet")
    (folder / INPUT_META).write_text(json.dumps({
        "season": int(season), "fetched_at": now.isoformat(timespec="seconds"),
        "rows": {k: int(len(v)) for k, v in frames.items()},
        "weeks": {k: sorted({int(w) for w in v["week"].dropna()}) if "week" in v else []
                  for k, v in frames.items()}}), encoding="utf-8")
    return folder


def load_inputs(directory: Path, season: int) -> dict | None:
    """The saved inputs for `season`, or None when absent or for another
    season. Returns {"xfp", "ngs", "depth", "defense", "reserve", "offense",
    "pfr", "routes", "prior_weekly", "meta"}."""
    folder = Path(directory) / INPUT_DIR
    try:
        meta = json.loads((folder / INPUT_META).read_text(encoding="utf-8"))
        if int(meta.get("season") or 0) != int(season):
            return None
        frames = {k: pd.read_parquet(folder / f"{k}.parquet") for k in ("xfp", "ngs", "depth")}
        dpath = folder / "defense.parquet"
        frames["defense"] = (pd.read_parquet(dpath) if dpath.exists()
                             else pd.DataFrame(columns=["team", "week"]))
        rpath = folder / "reserve.parquet"
        frames["reserve"] = (pd.read_parquet(rpath) if rpath.exists()
                             else pd.DataFrame(columns=["week", "gsis_id"]))
        for name, cols in (("offense", ["team", "week"]), ("pfr", ["pfr_id", "week"]),
                           ("routes", ["gsis_id", "week"]),
                           ("prior_weekly", ["player_id", "week"])):
            path = folder / f"{name}.parquet"
            frames[name] = pd.read_parquet(path) if path.exists() else pd.DataFrame(columns=cols)
    except (OSError, ValueError, KeyError) as exc:
        if folder.exists():                     # absent is normal; unreadable is not
            import sys
            print(f"[advanced] model inputs under {folder} not read: {type(exc).__name__}: "
                  f"{exc}", file=sys.stderr)
        return None
    for df in frames.values():
        if "gsis_id" in df:
            df["gsis_id"] = df["gsis_id"].map(normalize_id)
    return {**frames, "meta": meta}


def inputs_fresh(directory: Path, season: int, now, hours: float = INPUT_REFRESH_HOURS) -> bool:
    from datetime import datetime
    blob = load_inputs(directory, season)
    if blob is None:
        return False
    try:
        at = datetime.fromisoformat(str(blob["meta"]["fetched_at"]))
    except (KeyError, ValueError):
        return False
    return (now - at).total_seconds() < hours * 3600


# --------------------------------------------------------- serving context

@dataclass(frozen=True)
class AdvancedContext:
    """One week's features, ready for the dashboard to refine projections.

    `status` is what the page and the record say about the model: which
    model ran, or why the baseline stands."""

    model: "AdvancedModel | None"
    features: Mapping[str, Mapping[str, object]]
    week: int
    status: str
    inputs_as_of: str = ""
    #: team -> DEF features (team defenses have no gsis id; they are keyed
    #: by team, which IS their stable id — gridiron.ids.is_dst_id).
    defense: Mapping[str, Mapping[str, object]] = field(default_factory=dict)

    @property
    def active(self) -> bool:
        return self.model is not None and bool(self.features)

    def refine(self, gsis_id: str, position: str, baseline: float,
               ppg_to_date: float | None) -> tuple[float, dict] | None:
        """(advanced mean, the features used) or None to keep the baseline."""
        if not self.active or position not in (*POSITIONS, "K") \
                or position not in self.model.adv:
            return None
        row = self.features.get(normalize_id(gsis_id))
        if row is None or (row.get("_kind") == "K") != (position == "K"):
            return None
        full = {**row, "baseline": baseline,
                "ppg_to_date": baseline if ppg_to_date is None else ppg_to_date}
        mean = self.model.predict(position, full)
        return (None if mean is None else (round(mean, 3), full))

    def stacked(self, gsis_id: str, position: str, baseline: float,
                ppg_to_date: float | None, sleeper: float | None) -> float | None:
        if not self.active or sleeper is None or position not in (*POSITIONS, "K") \
                or position not in self.model.stack:
            return None
        row = self.features.get(normalize_id(gsis_id))
        if row is None or (row.get("_kind") == "K") != (position == "K"):
            return None
        full = {**row, "baseline": baseline, "sleeper": sleeper,
                "ppg_to_date": baseline if ppg_to_date is None else ppg_to_date}
        # the two-stage form reads the page's own advanced mean as an input
        # (docs/research/STACK_CALIBRATION.md); older forms ignore the key
        full["adv"] = self.model.predict(position, full)
        mean = self.model.predict(position, full, stacked=True)
        return None if mean is None else round(mean, 3)


    def stacked_mean(self, gsis_id: str, position: str, baseline: float,
                     ppg_to_date: float | None, sleeper: float | None) -> float | None:
        """The stack on the MEAN scale: what the page serves.

        The shipped stack has the per-position median line folded into its
        coefficients (`stack_form.calibration`), which is right for its error
        metric and wrong for a page that sums projections into lineups and
        P(win) and compares them with advanced_v1 means. The line is linear,
        so the mean-scale number is the composed ridge's raw output pushed
        back through it: (raw - a) / b, then floored at 0. Same start/sit
        ordering within a position; season-fold CV 2019-2025 ahead of
        advanced_v1 alone on start/sit AND error in every held-out season
        (docs/research/STACK_SERVING.md)."""
        if not self.active or sleeper is None or position not in POSITIONS \
                or position not in self.model.stack:
            return None
        line = ((self.model.meta.get("stack_form") or {}).get("calibration") or {}).get(position)
        if not line or float(line[1]) <= 0:
            return None
        row = self.features.get(normalize_id(gsis_id))
        if row is None or row.get("_kind") == "K":
            return None
        full = {**row, "baseline": baseline, "sleeper": sleeper,
                "ppg_to_date": baseline if ppg_to_date is None else ppg_to_date}
        full["adv"] = self.model.predict(position, full)
        raw = self.model.stack[position].predict_row(full)
        return round(max(0.0, (raw - float(line[0])) / float(line[1])), 3)

    def defense_projection(self, team: str) -> tuple[float, float] | None:
        """(mean, sd) for a team defense this week, or None."""
        if self.model is None or "DEF" not in self.model.adv:
            return None
        row = self.defense.get(str(team))
        if row is None:
            return None
        mean = self.model.adv["DEF"].predict_row(row)
        sd = float((self.model.meta.get("resid_sd") or {}).get("DEF") or 0.0)
        return round(mean, 3), sd

    def stacked_defense(self, team: str, sleeper: float | None) -> float | None:
        if self.model is None or sleeper is None or "DEF" not in self.model.stack:
            return None
        row = self.defense.get(str(team))
        if row is None:
            return None
        return round(self.model.stack["DEF"].predict_row({**row, "sleeper": sleeper}), 3)


def build_context(*, weeks: pd.DataFrame | None, inputs: Mapping | None,
                  injuries: pd.DataFrame | None, schedule: pd.DataFrame | None,
                  week: int, teams: Mapping[str, str] | None = None,
                  model: "AdvancedModel | None" = None, now=None,
                  max_age_days: int = MAX_INPUT_AGE_DAYS) -> AdvancedContext:
    """Assemble the week's features, or an inactive context with a reason.
    With `now`, inputs fetched more than `max_age_days` earlier are refused
    (the baseline stands and the status says how old they are)."""
    model = model if model is not None else AdvancedModel.load()
    if model is None:
        return AdvancedContext(None, {}, week, "baseline: the advanced model's "
                               "coefficients could not be read")
    min_week = int(model.meta.get("min_week") or 1)
    if week < min_week:
        return AdvancedContext(model, {}, week, f"baseline: the advanced model is "
                               f"trained on week {min_week} onward (thin history before)")
    if inputs is None:
        return AdvancedContext(model, {}, week, "baseline: advanced inputs (expected "
                               "points, Next Gen Stats, depth charts) not available "
                               "for this build")
    if weeks is None or len(weeks) == 0:
        return AdvancedContext(model, {}, week, "baseline: no box scores to build "
                               "advanced features from")
    if now is not None:
        from datetime import datetime, timezone
        try:
            at = datetime.fromisoformat(str((inputs.get("meta") or {}).get("fetched_at")))
            at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
            age = (now - at).days
        except (TypeError, ValueError):
            age = None
        if age is None or age > max_age_days:
            return AdvancedContext(model, {}, week, (
                f"baseline: advanced inputs are {age} days old (fetched "
                f"{(inputs.get('meta') or {}).get('fetched_at')}), past the "
                f"{max_age_days}-day limit" if age is not None else
                "baseline: advanced inputs carry no readable fetch time"))
    hist = history_frame(weeks, inputs["xfp"], inputs["ngs"], inputs.get("pfr"),
                         inputs.get("routes"))
    feats = features_as_of(hist, int(week), schedule=schedule,
                           practice=practice_from_injuries(injuries),
                           depth=inputs["depth"], teams=teams, reserve=inputs.get("reserve"),
                           offense=inputs.get("offense"))
    rows = {gid: {**{c: r.get(c) for c in FEATURE_COLUMNS}, "_kind": "skill"}
            for gid, r in zip(feats["gsis_id"], feats.to_dict("records"))}
    dh = inputs.get("defense")
    defense: dict[str, dict] = {}
    if dh is not None and len(dh):
        if "K" in weeks.get("position", pd.Series(dtype=str)).values:
            k = weeks.loc[weeks["position"] == "K", ["gsis_id", "week", "team", "league_points"]]
            k = k.assign(gsis_id=k["gsis_id"].map(normalize_id))
            kf = kicker_features_as_of(k, dh, int(week), schedule, teams=teams)
            for r in kf.to_dict("records"):
                rows[r["gsis_id"]] = {**{c: r.get(c) for c in KICKER_FEATURES}, "_kind": "K"}
        df = defense_features_as_of(dh, int(week), schedule)
        defense = {r["team"]: {c: r.get(c) for c in DEFENSE_FEATURES}
                   for r in df.to_dict("records")}
    as_of = str((inputs.get("meta") or {}).get("fetched_at") or "")
    ev = model.meta.get("evidence") or {}
    when = (f"season-fold CV {ev['seasons'][0]}-{ev['seasons'][-1]}"
            if ev.get("seasons") else f"out of sample {ev.get('test')}")
    status = (f"{NAME}: baseline refined by advanced stats ({when}: start/sit "
              f"{float(ev.get('adv_pairwise', 0)):.1%} vs baseline "
              f"{float(ev.get('baseline_pairwise', 0)):.1%}")
    if ev.get("stack_pairwise") is not None:
        status += (f"; {STACK_NAME} where Sleeper's pre-kickoff number is in: "
                   f"{float(ev['stack_pairwise']):.1%}, Sleeper {float(ev.get('sleeper_pairwise', 0)):.1%}")
    status += f"); inputs as of {as_of}"
    return AdvancedContext(model, rows, week, status, as_of, defense)


# ------------------------------------------------------- kickers & defenses

KICKER_FEATURES = ("k_ppg_season", "k_ppg_l3", "team_fga_pg", "team_xpa_pg",
                   "implied", "spread", "dome")
DEFENSE_FEATURES = ("dst_ppg_season", "dst_ppg_l3", "sacks_pg", "takeaways_pg",
                    "pa_pg", "opp_implied", "opp_sacks_allowed_pg",
                    "opp_giveaways_pg", "home", "spread")


def _regular(df: pd.DataFrame, col: str) -> pd.DataFrame:
    """Regular-season rows; a frame without the column is taken as all regular."""
    return df.loc[df[col] == "REG"] if col in df else df


def schedule_context(schedule: pd.DataFrame | None, week: int) -> dict[str, dict]:
    """team -> {opponent, home, spread (+ = favoured), implied, opp_implied, dome}."""
    if schedule is None or len(schedule) == 0:
        return {}
    games = schedule_index(schedule, int(week))
    s = _regular(schedule, "game_type")
    s = s.loc[s["week"] == int(week)]
    out: dict[str, dict] = {}
    for r in s.to_dict("records"):
        home, away = str(r["home_team"]), str(r["away_team"])
        line = r.get("spread_line")
        line = float(line) if line == line and line is not None else np.nan
        dome = 1.0 if str(r.get("roof") or "").lower() in ("dome", "closed") else 0.0
        # indoors there is no weather: wind 0, room temperature; outdoors the
        # forecast, unknown when the schedule has none
        wind = 0.0 if dome else pd.to_numeric(r.get("wind"), errors="coerce")
        temp = 70.0 if dome else pd.to_numeric(r.get("temp"), errors="coerce")
        for team, opp, is_home in ((home, away, 1.0), (away, home, 0.0)):
            out[team] = {"opponent": opp, "home": is_home,
                         "spread": line if is_home else -line,
                         "implied": getattr(games.get(team), "implied_total", np.nan),
                         "opp_implied": getattr(games.get(opp), "implied_total", np.nan),
                         "dome": dome, "wind": float(wind) if wind == wind else np.nan,
                         "temp": float(temp) if temp == temp else np.nan}
    return out


def defense_history(team_stats: pd.DataFrame | None,
                    schedule: pd.DataFrame | None) -> pd.DataFrame:
    """One row per team-week: the defense's league points (`defense_points`)
    and the counting stats the features read."""
    from gridiron.scoring import defense_points, points_allowed
    cols = ["team", "week", "opponent_team", "dst_points", "sacks", "takeaways",
            "points_allowed", "giveaways", "sacks_suffered", "fga", "xpa"]
    if team_stats is None or len(team_stats) == 0:
        return pd.DataFrame(columns=cols)
    t = _regular(team_stats, "season_type").copy()
    from gridiron.scoring import _DEFENSE_COMPONENTS
    scoring_cols = {c for cols in _DEFENSE_COMPONENTS.values() for c in cols}
    scorable = scoring_cols <= set(t.columns)
    allowed: dict[tuple[int, str], float] = {}
    if schedule is not None and len(schedule):
        s = _regular(schedule, "game_type")
        for r in s.itertuples():
            if r.home_score == r.home_score and r.home_score is not None:
                allowed[(int(r.week), str(r.home_team))] = float(r.away_score)
                allowed[(int(r.week), str(r.away_team))] = float(r.home_score)
    lines = {(int(r["week"]), str(r["team"])): r for r in t.to_dict("records")} if scorable else {}
    # A column the source did not carry is UNKNOWN for every team (rule #11);
    # the ridge fills it like any missing input instead of reading zero sacks.
    unknown = pd.Series(np.nan, index=t.index)
    num = lambda c: pd.to_numeric(t[c], errors="coerce") if c in t else unknown  # noqa: E731
    out = pd.DataFrame({
        "team": t["team"].astype(str), "week": t["week"].astype(int),
        "opponent_team": t["opponent_team"].astype(str),
        "points_allowed": [points_allowed(allowed.get((int(w), str(tm))), lines.get((int(w), str(o))))
                           for w, tm, o in zip(t["week"], t["team"], t["opponent_team"])],
        "sacks": num("def_sacks"),
        "takeaways": num("def_interceptions") + num("fumble_recovery_opp"),
        "giveaways": num("passing_interceptions") + num("sack_fumbles_lost")
        + num("rushing_fumbles_lost") + num("receiving_fumbles_lost"),
        "sacks_suffered": num("sacks_suffered"), "fga": num("fg_att"), "xpa": num("pat_att")})
    # The defense's points are scored only when every column the scoring
    # rules read is present; a frame missing one gets NaN, never a number
    # computed from zero sacks and takeaways. A game with a final score but no
    # opponent row is NaN too: its points-allowed tier is unknown.
    scores = pd.Series([allowed.get((int(w), str(tm)), np.nan)
                        for w, tm in zip(t["week"], t["team"])], index=t.index, dtype=float)
    out["dst_points"] = ([defense_points(r, pa) for r, pa in
                          zip(t.to_dict("records"), out["points_allowed"])]
                         if scorable else np.nan)
    out.loc[scores.notna() & out["points_allowed"].isna(), "dst_points"] = np.nan
    return out[cols]


def defense_features_as_of(dhist: pd.DataFrame, week: int,
                           schedule: pd.DataFrame | None) -> pd.DataFrame:
    """Per team: every DEF feature for `week` from earlier weeks only."""
    past = dhist.loc[dhist["week"] < int(week)].sort_values("week")
    ctx = schedule_context(schedule, week)
    if len(past) == 0 or not ctx:
        return pd.DataFrame(columns=["team", *DEFENSE_FEATURES])
    g = past.groupby("team")
    l3 = past.groupby("team").tail(3).groupby("team")
    base = pd.DataFrame({"dst_ppg_season": g["dst_points"].mean(),
                         "dst_ppg_l3": l3["dst_points"].mean(),
                         "sacks_pg": g["sacks"].mean(), "takeaways_pg": g["takeaways"].mean(),
                         "pa_pg": g["points_allowed"].mean(),
                         "sacks_suffered_pg": g["sacks_suffered"].mean(),
                         "giveaways_pg": g["giveaways"].mean()})
    rows = []
    for team, c in ctx.items():
        if team not in base.index:
            continue
        own, opp = base.loc[team], (base.loc[c["opponent"]] if c["opponent"] in base.index else None)
        rows.append({"team": team, **{k: own[k] for k in ("dst_ppg_season", "dst_ppg_l3",
                                                           "sacks_pg", "takeaways_pg", "pa_pg")},
                     "opp_implied": c["opp_implied"],
                     "opp_sacks_allowed_pg": np.nan if opp is None else opp["sacks_suffered_pg"],
                     "opp_giveaways_pg": np.nan if opp is None else opp["giveaways_pg"],
                     "home": c["home"], "spread": c["spread"]})
    return pd.DataFrame(rows)


def kicker_features_as_of(kweeks: pd.DataFrame, dhist: pd.DataFrame, week: int,
                          schedule: pd.DataFrame | None,
                          teams: Mapping[str, str] | None = None) -> pd.DataFrame:
    """Per kicker (gsis id): every K feature for `week` from earlier weeks.
    `kweeks` are kicker player-weeks (gsis_id, week, team, league_points)."""
    past = kweeks.loc[kweeks["week"] < int(week)].sort_values("week")
    if len(past) == 0:
        return pd.DataFrame(columns=["gsis_id", "team", *KICKER_FEATURES])
    g = past.groupby("gsis_id")
    l3 = past.groupby("gsis_id").tail(3).groupby("gsis_id")
    f = pd.DataFrame({"team": g["team"].last(), "k_ppg_season": g["league_points"].mean(),
                      "k_ppg_l3": l3["league_points"].mean()})
    f.index.name = "gsis_id"
    f = f.reset_index()
    if teams:
        f["team"] = [teams.get(gid) or t for gid, t in zip(f["gsis_id"], f["team"])]
    tpast = dhist.loc[dhist["week"] < int(week)].groupby("team")
    fga, xpa = tpast["fga"].mean(), tpast["xpa"].mean()
    ctx = schedule_context(schedule, week)
    f["team_fga_pg"] = [fga.get(t, np.nan) for t in f["team"]]
    f["team_xpa_pg"] = [xpa.get(t, np.nan) for t in f["team"]]
    for k in ("implied", "spread", "dome"):
        f[k] = [ctx.get(str(t), {}).get(k, np.nan) for t in f["team"]]
    return f
