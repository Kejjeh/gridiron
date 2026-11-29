"""WR-14: physical traits for veteran receivers and tight ends, alone and by role.

Height, weight and a size-adjusted speed score from the combine, for a
VETERAN (the players table's rookie season is before this season) whose
combine row joins through the crosswalk's PFR id (rule #3: ids only), plus
three trait-by-role interactions: height by his season-to-date red-zone and
end-zone target shares, and speed score by his season-to-date aDOT.

A missing combine row, a missing measurement, a rookie and a player whose
rookie season is unknown are all MISSING (the runner enters them as 0 plus
`<col>__known`); nothing is imputed. Pre-registration:
docs/research/blocks/WR-14.md.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import _common as C
import _p1a_pbp_roles as R
from gridiron.ids import normalize_id

ID = "WR-14"
TITLE = "Physical traits for veterans, alone and by role (WR and TE)"
TRAITS = ["height_in", "weight_lb", "speed_score"]
INTERACTIONS = ["ht_x_rz_share", "ht_x_ez_share", "speed_x_adot"]
COLUMNS = {"WR": TRAITS + INTERACTIONS, "TE": TRAITS + INTERACTIONS}
# Fixed centring constants for the interactions (pre-registered, not fitted):
# round numbers near the combine means for the position.
HEIGHT_CENTRE = {"WR": 73.0, "TE": 76.5}
SPEED_CENTRE = 100.0


def _nfl():
    import nflreadpy as nfl
    from nflreadpy.config import update_config

    from gridiron.paths import RESEARCH_CACHE
    update_config(cache_mode="filesystem", cache_dir=RESEARCH_CACHE / "nflreadpy",
                  cache_duration=30 * 86400, verbose=False)
    return nfl


def parse_height(value) -> float:
    """Combine `ht` "6-2" -> 74.0 inches; missing stays NaN. Anything else
    that is not missing raises (fail loud, never a guess)."""
    if value is None or (isinstance(value, float) and np.isnan(value)) or pd.isna(value):
        return float("nan")
    text = str(value).strip()
    feet, sep, inches = text.partition("-")
    if not sep or not feet.isdigit() or not inches.isdigit():
        raise ValueError(f"unparseable combine height {value!r}")
    return 12.0 * int(feet) + int(inches)


def speed_score(weight, forty) -> pd.Series:
    """Barnwell's speed score: weight x 200 / forty^4 (NaN if either is missing)."""
    w = pd.Series(weight, dtype="float64")
    f = pd.Series(forty, dtype="float64")
    return (w * 200.0 / f.where(f > 0) ** 4).astype("float64")


def combine_table() -> pd.DataFrame:
    """One row per PFR id: the latest combine season and its ht/wt/forty."""
    c = _nfl().load_combine().to_pandas()[["season", "pfr_id", "ht", "wt", "forty"]]
    c["pfr_id"] = c["pfr_id"].map(normalize_id)
    c = c.loc[c["pfr_id"] != ""].copy()
    c["height_in"] = c["ht"].map(parse_height)
    c["weight_lb"] = pd.to_numeric(c["wt"], errors="coerce")
    c["forty"] = pd.to_numeric(c["forty"], errors="coerce")
    c["combine_season"] = pd.to_numeric(c["season"], errors="coerce")
    c = c.sort_values("combine_season").drop_duplicates("pfr_id", keep="last")
    return c[["pfr_id", "combine_season", "height_in", "weight_lb", "forty"]]


def rookie_seasons() -> pd.Series:
    p = _nfl().load_players().to_pandas()[["gsis_id", "rookie_season"]]
    p["gsis_id"] = p["gsis_id"].map(normalize_id)
    p = p.loc[p["gsis_id"] != ""].drop_duplicates("gsis_id")
    return pd.to_numeric(p.set_index("gsis_id")["rookie_season"], errors="coerce")


def traits_for(keys: pd.DataFrame, crosswalk, combine: pd.DataFrame,
               rookie: pd.Series) -> pd.DataFrame:
    """The three traits on each target row; NaN unless he is a veteran with a
    combine row from before the row's season."""
    out = keys[R.KEY].copy().reset_index(drop=True)
    pfr = out["gsis_id"].map(lambda g: crosswalk.pfr(g) or "")
    comb = combine.set_index("pfr_id")
    first = out["gsis_id"].map(rookie).astype("float64")
    veteran = first.notna() & (first < out["season"])
    cseason = pfr.map(comb["combine_season"]).astype("float64")
    ok = veteran & cseason.notna() & (cseason < out["season"])
    ht = pfr.map(comb["height_in"]).astype("float64")
    wt = pfr.map(comb["weight_lb"]).astype("float64")
    forty = pfr.map(comb["forty"]).astype("float64")
    out["height_in"] = ht.where(ok)
    out["weight_lb"] = wt.where(ok)
    out["speed_score"] = speed_score(wt, forty).where(ok)
    return out


def adot_std(ctx, keys: pd.DataFrame) -> pd.DataFrame:
    """His mean air yards per target over his games this season before the
    week (targets with a recorded air_yards only; NaN with none)."""
    seasons = sorted(keys["season"].unique())
    pbp = ctx.pbp(seasons, [*R.TARGET_COLUMNS, "air_yards"])
    air = pd.to_numeric(pbp["air_yards"], errors="coerce")
    mask = R.is_target(pbp) & air.notna()
    t = pbp.loc[mask, ["season", "week", "receiver_player_id"]].assign(ay=air.loc[mask])
    t["gsis_id"] = C.ids(t["receiver_player_id"])
    t = t.loc[t["gsis_id"] != ""]
    g = t.groupby(R.KEY).agg(ay_sum=("ay", "sum"), ay_n=("ay", "size")).reset_index()
    hist = R.games_played(ctx, seasons)[R.KEY].merge(g, on=R.KEY, how="left")
    hist[["ay_sum", "ay_n"]] = hist[["ay_sum", "ay_n"]].fillna(0.0)
    r = C.as_of(keys[R.KEY], hist, ["gsis_id"], ["ay_sum", "ay_n"])
    r["adot_std"] = C.share(r["ay_sum_std"], r["ay_n_std"])
    return r[[*R.KEY, "adot_std"]]


def build(ctx):
    combine = combine_table()
    rookie = rookie_seasons()
    parts = []
    for pos in ("WR", "TE"):
        keys = ctx.keys_for(pos)
        tr = traits_for(keys, ctx.crosswalk, combine, rookie)
        rz = R.red_zone_shares(ctx, pos)[[*R.KEY, "rz_tgt_share_std", "ez_tgt_share_std"]]
        ad = adot_std(ctx, keys)
        f = tr.merge(rz, on=R.KEY, how="left").merge(ad, on=R.KEY, how="left")
        h = f["height_in"] - HEIGHT_CENTRE[pos]
        f["ht_x_rz_share"] = h * f["rz_tgt_share_std"]
        f["ht_x_ez_share"] = h * f["ez_tgt_share_std"]
        f["speed_x_adot"] = (f["speed_score"] - SPEED_CENTRE) * f["adot_std"]
        parts.append(f[[*R.KEY, *TRAITS, *INTERACTIONS]])
    return pd.concat(parts, ignore_index=True)
