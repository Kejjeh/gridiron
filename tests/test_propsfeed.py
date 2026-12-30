"""The page blends a consensus player-props projection into the stack
(gridiron.propsfeed; owner decision 2026-12-13). Synthetic props only: no
third-party data is committed."""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from gridiron import dashboard as D
from gridiron import propsfeed as P
from gridiron.ingest import Manifest
from gridiron.league_config import DEFAULT_SCORING
from gridiron.models import advanced as A
from gridiron.models import validated_signals as V
from gridiron.projection import Projection
from gridiron.scoring import fantasy_points

from test_shadow import _load

UTC = timezone.utc
NOW = datetime(2026, 12, 16, 15, 0, tzinfo=UTC)


def prop(market, pid, name, pos, line, over, under=None, own=None):
    return {"market_id": P.MARKETS[market],
            "participant": {"id": pid, "name": name, "player": {"position": pos}},
            "over": {"consensus_line": line, "consensus_odds": over,
                     **({"line": line, "odds": own} if own is not None else {})},
            "under": {"consensus_line": line, "consensus_odds": under if under is not None else -110}}


def rb(pid="101", name="Avery Back Jr.", **over):
    o = {"anyTD": 120, "rushYds": -115, "recYds": -110, "recs": -120, **over}
    return [prop("anyTD", pid, name, "RB", 0.5, o["anyTD"]),
            prop("rushYds", pid, name, "RB", 64.5, o["rushYds"]),
            prop("recYds", pid, name, "RB", 18.5, o["recYds"]),
            prop("recs", pid, name, "RB", 2.5, o["recs"])]


def test_the_maths_matches_its_definitions():
    assert P.decimal_odds(-110) == 1.91 and P.decimal_odds(150) == 2.5
    p = P.p_over(-110)
    assert p == pytest.approx(1 / 1.91 / P.VIG)
    assert P.poisson_rate(p, 1) == pytest.approx(-math.log(1 - p))
    lam = P.poisson_rate(0.6, 3)                     # P(X >= 3) = 0.6
    tail = 1 - sum(math.exp(-lam) * lam ** i / math.factorial(i) for i in range(3))
    assert tail == pytest.approx(0.6, abs=1e-9)
    # an over priced at even odds after the vig: the median sits just under the line
    assert P.yardage_median(60.5, 100) < 60.5
    assert P.yardage_median(60.5, -200) > 60.5       # the over is favoured: median above
    assert P.p_over(100000) == 0.05 and P.p_over(-5000) < 0.95   # the vig keeps it under the cap
    assert math.isnan(P.p_over(-100000)) and math.isnan(P.p_over("x"))   # no usable price


def test_a_complete_back_is_scored_by_the_leagues_rules():
    out, why = P.project({"props": rb()}, None, None)
    assert set(out) == {"101"} and out["101"]["position"] == "RB"
    g = {"anyTD": P.poisson_rate(P.p_over(120), 1),
         "rushYds": P.yardage_median(64.5, -115), "recYds": P.yardage_median(18.5, -110),
         "recs": P.poisson_rate(P.p_over(-120), 3)}
    want = fantasy_points({"rushing_yards": g["rushYds"], "receiving_yards": g["recYds"],
                           "receptions": g["recs"], "rushing_tds": g["anyTD"]}, DEFAULT_SCORING)
    assert out["101"]["points"] == pytest.approx(want, abs=1e-3)


def test_a_missing_or_garbled_market_leaves_the_player_out_never_a_partial_number():
    out, why = P.project({"props": rb()[:3]}, None, None)       # no receptions market
    assert out == {} and why["incomplete props"] == 1
    bad = rb(rushYds=-400)                                     # yardage priced past 250: garbled
    out, _ = P.project({"props": bad}, None, None)
    assert out == {}


def test_offers_join_by_the_sources_own_id_and_a_later_snapshot_wins():
    first = {"props": rb()}
    later = {"props": [], "offers": [{"market_id": P.MARKETS["rushYds"], "name": "Avery Back",
                                      "position": "RB", "odds": -115, "line": 90.5}]}
    base, _ = P.project(first, None, None)
    moved, _ = P.project(first, later, None)
    assert moved["101"]["points"] > base["101"]["points"]      # the later rushing line is used
    stranger = {"props": [], "offers": [{"market_id": P.MARKETS["rushYds"], "name": "Nobody Known",
                                         "position": "RB", "odds": -115, "line": 90.5}]}
    assert P.project(first, stranger, None)[0] == base         # an offer with no id abstains


def _xwalk(tmp_path):
    path = tmp_path / "crosswalk.csv"
    path.write_text("fantasypros_id,gsis_id,name\n101,00-0000101,A\n202,00-0000202,B\n"
                    "202,00-0000999,B2\n", encoding="utf-8")
    return path


GAMES = [("LA", "JAX"), ("DET", "CHI")]                        # this week's schedule (nflverse codes)


def in_game(props, event, *teams, scored=False):
    """The same props, dated the way the source does: an event, and each player's team."""
    out = []
    for i, p in enumerate(props):
        player = {**p["participant"]["player"], "team": teams[i % len(teams)]}
        out.append({**p, "event_id": event, "participant": {**p["participant"], "player": player},
                    "scoring": {"is_scored": scored, "actual": 0}})
    return out


def _fetch(docs):
    def fetch(url):
        v = docs.get(url.rsplit("/", 1)[-1])
        return v if isinstance(v, str) or v is None else json.dumps(v)
    return fetch


def test_build_feed_keys_by_gsis_and_refuses_an_empty_week(tmp_path):
    docs = {"2026week150": {"props": in_game(rb() + rb("202", "Twin Id"), 7, "DET", "CHI")},
            "2026lastIndex15.txt": "0"}
    fetch = _fetch(docs)
    blob = P.build_feed(2026, 15, _xwalk(tmp_path), GAMES, now=NOW, fetch=fetch)
    assert set(blob["players"]) == {"00-0000101"}              # an fp id on two gsis ids is dropped
    assert blob["left_out"]["fantasypros id not in the crosswalk"] == 1
    with pytest.raises(RuntimeError):
        P.build_feed(2026, 16, _xwalk(tmp_path), GAMES, now=NOW, fetch=lambda url: None)


@pytest.mark.parametrize("scored", [True, False])
def test_last_weeks_props_in_this_weeks_files_are_refused(tmp_path, scored):
    """2026-12-29: every week-17 file of the source held week 16's games, and the
    page blended them for 171 players. A Monday game not yet settled carries no
    "scored" flag, so the schedule decides, not the flag."""
    stale = {"props": in_game(rb(), 7, "DET", "NYG", scored=scored),
             "offers": [{"market_id": P.MARKETS["rushYds"], "name": "Avery Back",
                         "position": "RB", "odds": -115, "line": 90.5}]}
    docs = {"2026week170": stale, "2026week171": stale, "2026lastIndex17.txt": "1",
            "2026carry17.json": stale}
    with pytest.raises(RuntimeError, match="hold no week-17 game"):
        P.build_feed(2026, 17, _xwalk(tmp_path), GAMES, now=NOW, fetch=_fetch(docs))
    with pytest.raises(RuntimeError, match="cannot be dated"):
        P.build_feed(2026, 17, _xwalk(tmp_path), [], now=NOW, fetch=_fetch(docs))


def test_a_mixed_file_keeps_this_weeks_games_and_no_undated_offer():
    offers = [{"market_id": P.MARKETS["rushYds"], "name": "Avery Back", "position": "RB",
               "odds": -115, "line": 90.5}]
    now, old = in_game(rb(), 8, "LAR", "JAC"), in_game(rb("202", "Old Game"), 7, "DET", "NYG")
    doc, left = P.this_weeks_props({"props": now + old, "offers": offers}, GAMES)
    assert doc["props"] == now and left == 4                   # LAR at JAC is the schedule's LA at JAX
    assert doc["offers"] == []                                 # a name and a line, no event: undatable
    doc, left = P.this_weeks_props({"props": now, "offers": offers}, GAMES)
    assert doc["offers"] == offers and left == 0
    one_team = in_game(rb("202", "Half Known"), 9, "DET")      # an event with one team proves nothing
    doc, left = P.this_weeks_props({"props": now + one_team, "offers": offers}, GAMES)
    assert doc["props"] == now and left == 4 and doc["offers"] == offers
    assert P.this_weeks_props(None, GAMES) == (None, 0)


def test_a_feed_saved_before_the_week_check_is_not_read(tmp_path):
    """The bad week-17 feed was carried from build to build for up to 12 hours."""
    P.write_feed(tmp_path, {"source": "props_consensus", "season": 2026, "week": 17,
                            "fetched_at": NOW.isoformat(), "players": {"g1": {"points": 14.0}}})
    assert P.read_feed(tmp_path, season=2026, week=17) is None


def test_the_pull_step_dates_the_props_by_the_cached_schedule(tmp_path, capsys):
    pw = _load("props_pull_week", "scripts/ingest/pull_week.py")
    m = Manifest(tmp_path, {}, 2026)
    (tmp_path / "league.json").write_text(json.dumps({"state": {"season": 2026, "week": 17}}))
    m.record("sleeper_league", path=tmp_path / "league.json", rows=1, source="t", as_of=NOW)
    m.record("crosswalk", path=_xwalk(tmp_path), rows=2, source="t", as_of=NOW)
    pd.DataFrame({"week": [16, 17, 17], "game_type": ["REG"] * 3, "away_team": ["DET", "LA", "DET"],
                  "home_team": ["NYG", "JAX", "CHI"]}).to_csv(tmp_path / "sched.csv", index=False)
    m.record("schedules", path=tmp_path / "sched.csv", rows=3, source="t", as_of=NOW)
    docs = {"2026week170": {"props": in_game(rb(), 7, "DET", "NYG", scored=True)}}
    pw.pull_props_feed(m, NOW, False, fetch=_fetch(docs))
    assert "hold no week-17 game" in capsys.readouterr().err
    assert not (tmp_path / P.FEED_FILE).exists()               # the page serves the stack alone
    docs["2026week170"] = {"props": in_game(rb(), 8, "DET", "CHI")}
    pw.pull_props_feed(m, NOW, False, fetch=_fetch(docs))
    assert set(P.read_feed(tmp_path, season=2026, week=17)["players"]) == {"00-0000101"}


def test_the_page_blends_only_a_fresh_feed_for_this_week(tmp_path):
    blob = {"source": P.SOURCE, "season": 2026, "week": 15,
            "fetched_at": (NOW - timedelta(hours=2)).isoformat(), "players": {"g1": {"points": 14.0}}}
    P.write_feed(tmp_path, blob)
    feed = P.read_feed(tmp_path, season=2026, week=15)
    assert P.props_number(feed, "g1", NOW) == 14.0
    assert P.props_number(feed, "g2", NOW) is None
    assert P.read_feed(tmp_path, season=2026, week=16) is None
    assert P.props_number(feed, "g1", NOW + timedelta(hours=P.MAX_AGE_HOURS)) is None
    assert P.blend(10.0, 14.0) == pytest.approx(12.0)
    assert "OFF" in P.status_note(None, 0, NOW)
    assert "OFF" in P.status_note(feed, 0, NOW + timedelta(hours=P.MAX_AGE_HOURS))
    assert "50% stack + 50%" in P.status_note(feed, 3, NOW)
    assert "50% stack, 50% consensus" in D.PROPS_LABEL


def test_the_explain_line_shows_every_step_and_the_blend_is_registered():
    proj = Projection(11.0, 4.0, (), (), {"baseline_mean": 8.0, "adv_mean": 9.0,
                                          "sleeper_mean": 11.0, "stack_mean": 10.0,
                                          "props_mean": 14.0, "system": A.STACK_NAME}, D.PROPS_LABEL)
    assert "-> 10.00 stacked with Sleeper's 11.00 -> 11.00 blended with player props' 14.00" \
        in proj.explain()
    assert P.NAME in V.FEATS and V.VALIDATED[P.NAME]["pairwise_delta"] > 0 \
        and V.VALIDATED[P.NAME]["mae_delta"] < 0
    assert "vegas" not in D.PROPS_LABEL.lower()                 # the page names no third party
