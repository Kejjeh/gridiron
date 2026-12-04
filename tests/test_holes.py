"""Lineup holes ahead (gridiron.holes): a starter's proven bye that no bench
player can cover. Pins the 2026 week-13/14 shape: a kicker's bye with no
second kicker, a tight end's bye with no second tight end, and a receiver's
bye a bench receiver covers. Invented ids."""
from __future__ import annotations

from gridiron.alerts import build_alerts
from gridiron.holes import lineup_holes

SLOTS = ["QB", "RB", "WR", "TE", "FLEX", "K", "DST"]


def rec(**over):
    roster = [
        {"sleeper_id": "qb", "name": "Q", "position": "QB", "lineup": "START"},
        {"sleeper_id": "rb", "name": "R", "position": "RB", "lineup": "START"},
        {"sleeper_id": "wr", "name": "W", "position": "WR", "lineup": "START"},
        {"sleeper_id": "te", "name": "T", "position": "TE", "lineup": "START"},
        {"sleeper_id": "fx", "name": "F", "position": "RB", "lineup": "START"},
        {"sleeper_id": "k", "name": "Kick", "position": "K", "lineup": "BENCH"},
        {"sleeper_id": "PIT", "name": "PIT DST", "position": "DEF", "lineup": "START"},
        {"sleeper_id": "wr2", "name": "W2", "position": "WR", "lineup": "BENCH"},
        {"sleeper_id": "ir", "name": "Hurt TE", "position": "TE", "lineup": "IR"},
    ]
    byes = {"qb": "", "rb": "", "wr": "15", "te": "14", "fx": "", "k": "14", "PIT": "",
            "wr2": "", "ir": ""}
    r = {"season": 2026, "week": 13, "slots": SLOTS,
         "best_lineup": ["qb", "rb", "wr", "te", "fx", "k", "PIT"], "roster": roster,
         "ros": {"through_week": 17, "players": [{"sleeper_id": s, "byes": b}
                                                 for s, b in byes.items()]}}
    r.update(over)
    return r


def test_a_bye_with_no_bench_cover_is_a_hole_and_a_covered_one_is_not():
    holes, notes = lineup_holes(rec())
    got = {(h.week, h.slot, h.starter_id, h.cover_id) for h in holes}
    assert got == {(14, "TE", "te", ""), (14, "K", "k", ""), (15, "WR", "wr", "wr2")}
    assert not notes
    te = next(h for h in holes if h.slot == "TE")
    assert te.open and "nobody on your bench can play TE" in te.describe()
    assert "W2 on your bench can take the slot" in next(h for h in holes if h.week == 15).describe()


def test_weeks_stop_at_the_horizon_and_this_week_is_the_boards():
    holes, _ = lineup_holes(rec(week=16))
    assert {h.week for h in holes} <= {17}
    r = rec()
    r["ros"]["players"][2]["byes"] = "13"            # this week: the Action Desk's job
    assert not [h for h in lineup_holes(r)[0] if h.week == 13]


def test_an_unknown_bye_is_said_never_assumed():
    r = rec()
    r["ros"]["players"] = [p for p in r["ros"]["players"] if p["sleeper_id"] != "wr2"]
    holes, notes = lineup_holes(r)
    assert any("bye UNKNOWN" in n and "W2" in n for n in notes)
    assert next(h for h in holes if h.week == 15).open       # W2 is not assumed to play
    assert lineup_holes({"week": 13})[1]                       # no ROS block: UNKNOWN


def test_an_open_hole_alerts_once_per_starter_and_week():
    alerts = [a for a in build_alerts(rec()) if a.kind == "hole"]
    assert sorted(a.key for a in alerts) == ["hole:k:s2026w14", "hole:te:s2026w14"]
    assert all("plan a pickup" in a.lines[0] for a in alerts)


def _pool(r):
    """Free agents and others in the ROS block, with per-week lines."""
    r["ros"]["players"] += [
        {"sleeper_id": "fa_te1", "name": "Stream TE", "position": "TE", "team": "AAA",
         "held_by": "FA", "byes": "", "weeks": "14:BBB:7.5 15:CCC:6"},
        {"sleeper_id": "fa_te2", "name": "Better TE", "position": "TE", "team": "DDD",
         "held_by": "FA", "byes": "", "weeks": "14:EEE:9.25 15:FFF:5"},
        {"sleeper_id": "fa_te3", "name": "Idle TE", "position": "TE", "team": "GGG",
         "held_by": "FA", "byes": "", "weeks": "14:HHH:8", "last_game": 8, "idle_games": 4},
        {"sleeper_id": "fa_bye", "name": "Bye TE", "position": "TE", "team": "III",
         "held_by": "FA", "byes": "14", "weeks": "15:JJJ:12"},
        {"sleeper_id": "taken", "name": "Owned TE", "position": "TE", "team": "KKK",
         "held_by": "rostered", "byes": "", "weeks": "14:LLL:15"},
        {"sleeper_id": "fa_k", "name": "Stream K", "position": "K", "team": "MMM",
         "held_by": "FA", "byes": "", "weeks": "14:NNN:8.1"},
        {"sleeper_id": "fa_wr", "name": "Free WR", "position": "WR", "team": "OOO",
         "held_by": "FA", "byes": "", "weeks": "14:PPP:20"},
    ]
    return r


def test_an_open_hole_names_that_weeks_best_free_agents_by_that_weeks_line():
    holes, _ = lineup_holes(_pool(rec()))
    te = next(h for h in holes if h.slot == "TE")
    # that week's line only: free, the right position, a game that week;
    # never another roster's player, never one on bye that week
    assert [f.sleeper_id for f in te.fillers] == ["fa_te2", "fa_te3", "fa_te1"]
    assert te.fillers[0].opponent == "EEE" and te.fillers[0].points == 9.25
    k = next(h for h in holes if h.slot == "K")
    assert [f.sleeper_id for f in k.fillers] == ["fa_k"]
    text = te.describe()
    assert "Better TE (DDD vs EEE, 9.2)" in text
    assert "no game since wk8" in text                 # shown, never re-ranked
    assert "availability UNVERIFIED" in text
    # a covered bye names no free agents
    assert not next(h for h in holes if h.week == 15).fillers


def test_no_per_week_lines_means_no_names_and_says_so():
    holes, _ = lineup_holes(rec())                      # no pool in the block
    te = next(h for h in holes if h.slot == "TE")
    assert te.fillers == ()
    assert "no free agent with a projected game" in te.describe()


def test_the_hole_alert_carries_the_free_agents():
    a = next(a for a in build_alerts(_pool(rec())) if a.key == "hole:te:s2026w14")
    assert "Better TE" in a.lines[0]
