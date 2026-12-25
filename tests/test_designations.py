"""Injury tags stay current through every kickoff (`gridiron.designations`).

The once-a-day player map cannot cover a game day by itself: from Sept 24 to
Dec 24, 2026 the last board before a kickoff had lineup advice at 26 of 83
kickoffs. The replay below runs a whole game day build by build, through the
real pull step and the real gate, and fails if any kickoff's last board is
without advice or carries tags read before the inactives were named.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from gridiron import designations as tags
from gridiron import shadow as SH
from gridiron.freshness import DayShape, SourceFreshness, Status, assess, day_shape
from gridiron.gating import build_gate
from gridiron.ingest import Manifest

ROOT = Path(__file__).resolve().parents[1]
UTC, ET = timezone.utc, ZoneInfo("America/New_York")
SUN = datetime(2026, 12, 20, 17, 45, tzinfo=UTC)           # 12:45 PM ET


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _row(sid, status=None, part=None, *, points=5.0):
    return {"player_id": str(sid), "team": "NYJ", "opponent": "MIA",
            "stats": {"rec_yd": points * 10},
            "player": {"injury_status": status, "injury_body_part": part}}


def _league(**tagged):
    """A believable week: 400 players listed, 60 of them tagged Out."""
    rows = {str(i): _row(i, "Out" if i < 1060 else None) for i in range(1000, 1400)}
    for sid, tag in tagged.items():
        rows[sid.lstrip("p")] = _row(sid.lstrip("p"), tag, "Knee" if tag else None)
    return list(rows.values())


def _fetch(rows):
    return lambda url: rows() if url.endswith("=WR") else []


def _feed(rows, at):
    blob = SH.fetch_sleeper(2026, 15, fetch=_fetch(lambda: rows), now=at)
    return {**blob, "fetched_at_dt": at}


def _map(age_hours, now=SUN, **kw):
    return assess(tags.SOURCE, now=now, as_of=now - timedelta(hours=age_hours), rows=11000, **kw)


PLAYERS = {"7": {"full_name": "A", "injury_status": "Questionable", "injury_body_part": "Calf"},
           "8": {"full_name": "B", "injury_status": None},
           "9": {"full_name": "C", "injury_status": "Questionable"}}


# ---- one build -------------------------------------------------------------

def test_the_newer_read_supplies_the_tag_and_its_date():
    feed = _feed(_league(p7=None, p8="Out"), SUN - timedelta(minutes=10))
    players, sources, read = tags.refresh(PLAYERS, [_map(9)], feed, now=SUN)
    assert players["7"]["injury_status"] is None, "a cleared tag is cleared"
    assert players["7"]["injury_body_part"] is None
    assert players["8"]["injury_status"] == "Out"
    assert players["8"]["injury_body_part"] == "Knee"
    (src,) = sources
    assert src.status is Status.FRESH and src.as_of == SUN - timedelta(minutes=30), \
        "a cached answer can be 20 minutes older than the request"
    assert "at most 30 min old" in src.reason and "player map of 2026-12-20 08:45" in src.reason
    assert read.used and read.changed == 2
    assert PLAYERS["8"]["injury_status"] is None, "the caller's records are not edited"


def test_a_player_the_feed_does_not_list_is_unread_never_healthy():
    feed = _feed(_league(p7="Out"), SUN - timedelta(minutes=10))
    players, _, _ = tags.refresh(PLAYERS, [_map(9)], feed, now=SUN)
    assert tags.unread(players["8"]) and tags.unread(players["9"])
    assert players["9"]["injury_status"] == "Questionable", "the last tag stays, marked"
    assert not tags.unread(players["7"])
    # A map still inside the limit is itself a current read for him.
    players, _, _ = tags.refresh(PLAYERS, [_map(5)], feed, now=SUN)
    assert not tags.unread(players["8"])


def test_a_row_without_the_tag_field_is_not_a_clean_bill_of_health():
    assert tags.row_tag({"player_id": "1"}) is None
    assert tags.row_tag({"player": {"first_name": "A"}}) is None
    assert tags.row_tag({"player": {"injury_status": None}}) == ("", "")


@pytest.mark.parametrize("feed,mapped,why", [
    (None, _map(9), "no projections feed"),
    ({"fetched_at_dt": SUN, "tags": None}, _map(9), "no projections feed with tags"),
    (_feed(_league(), SUN - timedelta(hours=7)), _map(9), "no fresher"),
    (_feed(_league(), SUN - timedelta(hours=3)), _map(1), "read after the feed"),
    (_feed(_league(), SUN + timedelta(hours=1)), _map(9), "after this machine's clock"),
    (_feed(_league()[:200], SUN), _map(9), "too few to believe"),
    (_feed([_row(i) for i in range(1000, 1400)], SUN), _map(9), "too few to believe"),
    (_feed(_league(), SUN), _map(80), "too old for teams"),
    (_feed(_league(), SUN), SourceFreshness(tags.SOURCE, Status.MISSING, None, 0, None, "x"),
     "no player map"),
])
def test_a_feed_that_cannot_be_believed_changes_nothing(feed, mapped, why):
    players, sources, read = tags.refresh(PLAYERS, [mapped], feed, now=SUN)
    assert (players, sources) == (PLAYERS, [mapped]) and not read.used
    assert why in read.reason


# ---- a whole game day ------------------------------------------------------

GAME_DAYS = {
    "a Sunday": [(2026, 12, 20, 13, 0), (2026, 12, 20, 16, 5), (2026, 12, 20, 16, 25),
                 (2026, 12, 20, 20, 20)],
    "Christmas, a Friday": [(2026, 12, 25, 13, 0), (2026, 12, 25, 16, 30), (2026, 12, 25, 20, 15)],
    "a December Saturday": [(2026, 12, 26, 13, 0), (2026, 12, 26, 16, 30), (2026, 12, 26, 20, 15)],
    "a Monday night": [(2026, 12, 21, 20, 15)],
}


def _builds(kicks):
    """The builds of a game day: the push service asks for one every quarter
    hour from 90 minutes before a kickoff to four and a half hours after it."""
    out, t = [], min(kicks) - timedelta(minutes=90)
    while t <= max(kicks):
        if any(k - timedelta(minutes=90) <= t <= k + timedelta(hours=4.5) for k in kicks):
            out.append(t)
        t += timedelta(minutes=15)
    return out


def _replay(tmp_path, kicks, *, feed_works=True):
    """{kickoff: (gate, tag of the player ruled out, when tags were read)} on
    the last board built before each kickoff."""
    pull = _load("designations_pull_week", "scripts/ingest/pull_week.py")
    m = Manifest(tmp_path, {}, 2026)
    first = min(kicks)
    league = tmp_path / "sleeper_league.json"
    league.write_text(json.dumps({"state": {"season": 2026, "week": 15}}), encoding="utf-8")
    m.record("sleeper_league", path=league, rows=1, source="t", as_of=first)
    m.read_frame = lambda name: pd.DataFrame([
        {"season": 2026, "week": 15, "game_type": "REG", "home_team": f"H{i}",
         "away_team": f"A{i}", "gameday": f"{k.astimezone(ET):%Y-%m-%d}",
         "gametime": f"{k.astimezone(ET):%H:%M}"} for i, k in enumerate(kicks)])
    # the day's one player-map request, at 4:28 AM ET as on Dec 24
    map_at = first.astimezone(ET).replace(hour=4, minute=28).astimezone(UTC)
    clock = {}

    def rows():
        if not feed_works:
            raise RuntimeError("feed down")
        # one player per kickoff, ruled out with the inactives 90 minutes before
        return _league(**{f"p{i}": "Out" if clock["now"] >= k - timedelta(minutes=90) else None
                          for i, k in enumerate(kicks)})

    boards = {}
    for now in _builds(kicks):
        clock["now"] = now
        pull.pull_shadow(m, now, False, fetch=_fetch(rows))
        others = [assess(n, now=now, as_of=now, rows=9)
                  for n in ("sleeper_league", "injuries", "schedules")]
        players, sources, _ = tags.refresh(
            {str(i): {"injury_status": None} for i in range(len(kicks))},
            [*others, assess(tags.SOURCE, now=now, as_of=map_at, rows=11000)],
            SH.read_shadow(tmp_path, season=2026, week=15), now=now)
        read_at = next(s.as_of for s in sources if s.name == tags.SOURCE)
        for i, k in enumerate(kicks):
            if now < k:
                boards[k] = (build_gate(sources), players[str(i)]["injury_status"], read_at)
    return boards


@pytest.mark.parametrize("day", GAME_DAYS)
def test_every_kickoff_of_a_game_day_has_advice_built_on_current_tags(tmp_path, day):
    kicks = [datetime(*k, tzinfo=ET).astimezone(UTC) for k in GAME_DAYS[day]]
    boards = _replay(tmp_path, kicks)
    assert set(boards) == set(kicks)
    for k, (gate, tag, read_at) in boards.items():
        when = f"{k.astimezone(ET):%a %H:%M ET}"
        assert not gate.withheld, f"{when}: {gate.notes()}"
        assert tag == "Out", f"{when}: a player ruled out with the inactives reads as playing"
        assert k - read_at <= timedelta(minutes=35), f"{when}: tags read {k - read_at} before"


def test_without_the_feed_the_same_sunday_withholds_as_before(tmp_path):
    """The gate is not widened: with only the 4:28 AM map, every kickoff of
    the day is past the 6 h limit and says so."""
    kicks = [datetime(*k, tzinfo=ET).astimezone(UTC) for k in GAME_DAYS["a Sunday"]]
    boards = _replay(tmp_path, kicks, feed_works=False)
    for gate, _, _ in boards.values():
        assert set(gate.withheld) == {"lineup", "waiver", "matchup"}
        assert "over the 6h gameday limit" in gate.why("lineup")


def test_december_saturdays_are_game_days_and_september_ones_are_not():
    assert day_shape(datetime(2026, 12, 26, 18, tzinfo=UTC)) is DayShape.GAMEDAY
    assert day_shape(datetime(2027, 1, 2, 18, tzinfo=UTC)) is DayShape.GAMEDAY
    assert day_shape(datetime(2026, 12, 12, 18, tzinfo=UTC)) is DayShape.PLANNING
    assert day_shape(datetime(2026, 9, 26, 18, tzinfo=UTC)) is DayShape.PLANNING


def test_the_feed_is_read_every_build_near_a_kickoff_and_two_hourly_otherwise(tmp_path):
    kick = SUN + timedelta(minutes=15)
    assert SH.refresh_hours([kick], SUN) == SH.KICKOFF_REFRESH_HOURS
    assert SH.refresh_hours([kick], SUN - timedelta(hours=6)) == SH.REFRESH_HOURS
    assert SH.refresh_hours([kick], kick + timedelta(minutes=1)) == SH.REFRESH_HOURS
    # a file from before tags were kept is read again at once
    old = {"source": "sleeper", "season": 2026, "week": 15, "fetched_at": SUN.isoformat(),
           "players": {"1": {"points": 3.0}}}
    SH.write_shadow(tmp_path, old)
    assert SH.read_shadow(tmp_path, season=2026, week=15)["tags"] is None
    assert not SH.is_fresh(tmp_path, season=2026, week=15, now=SUN)


# ---- the page --------------------------------------------------------------

def test_the_board_gives_advice_again_and_benches_the_starter_just_ruled_out(tmp_path, capsys):
    """The once-a-day map is 26 h old, as on most of a game day. With the feed,
    the same cache gives advice, and a starter the feed says is Out is not in
    the best lineup."""
    scn = _load("designations_scn", "scripts/weekly/dashboard_scenarios.py")
    cli = _load("designations_dash", "scripts/weekly/dashboard.py")

    def render(tag, feed_tags, unlisted=(), edits=()):
        root, out = tmp_path / tag, tmp_path / f"out_{tag}"
        scn.build_scenario(root, "designations", now=scn.NOW)
        for edit in edits:
            edit(root)
        if feed_tags is not None:
            players = json.loads((root / "season2026/sleeper_players.json").read_text("utf-8"))
            listed = {sid: ("", "") for sid in players} | {
                str(i): ("Out" if i < 90060 else "", "") for i in range(90000, 90400)}
            SH.write_shadow(root / "season2026", {
                "source": "sleeper", "season": 2026, "week": 3, "players": {},
                "fetched_at": (scn.NOW - timedelta(minutes=5)).isoformat(),
                "tags": {k: v for k, v in (listed | feed_tags).items() if k not in unlisted}})
        cli.main(["--cache-root", str(root), "--owner", "fixture_owner", "--write",
                  "--out-dir", str(out), "--archive-root", str(tmp_path / f"arch_{tag}"),
                  "--now", scn.NOW.isoformat(), "--no-archive"])
        return json.loads((out / "dashboard_latest.json").read_text("utf-8"))

    old = render("old", None)
    assert set(old["withheld_actions"]) == {"lineup", "waiver", "matchup"}
    assert "from the player map" in capsys.readouterr().out
    new = render("new", {})
    assert new["withheld_actions"] == []
    assert "from the projections feed, at most 25 min old" in capsys.readouterr().out
    assert new["best_lineup"][1]                       # a running back starts
    ruled_out = new["best_lineup"][1]
    hurt = render("hurt", {ruled_out: ("Out", "Knee")})
    assert ruled_out not in hurt["best_lineup"] and hurt["withheld_actions"] == []

    # Two players the feed does not list: his own kicker and a free agent the
    # page projects. No number for either, so neither can be in a move.
    def number(rec, sid):
        rows = {p["sleeper_id"]: p for p in rec["roster"]} | {
            p["id"]: p for p in rec["radar"]["pool"]}
        return rows[sid]["projected"]
    free = new["radar"]["pool"][0]["id"]
    gone = render("gone", {}, unlisted=("1945", free))
    for sid in ("1945", free):
        assert number(new, sid) is not None and number(gone, sid) is None

    # The same two, last seen Out: an old Out is not a 0 either, so nothing
    # says he is not playing. His starter gets a check, named and never ordered.
    def last_seen(sid, tag):
        path = "season2026/sleeper_players.json"
        def edit(root):
            blob = json.loads((root / path).read_text("utf-8"))
            blob[sid]["injury_status"] = tag
            (root / path).write_text(json.dumps(blob), "utf-8")
        return edit
    old_out = render("old_out", {}, unlisted=("1945", free),
                     edits=(last_seen("1945", "Out"), last_seen(free, "Out")))
    assert number(old_out, "1945") is None and number(old_out, free) is None
    assert not [a for a in old_out["actions"] if a["status"] != "WITHHELD"
                and {"1945", free} & set(a["player_ids"])]
    asked = [a for a in old_out["actions"] if a["player_ids"] == ["1945"]]
    assert [(a["kind"], a["status"]) for a in asked] == [("verify", "WITHHELD")]
    assert "last tagged Out" in asked[0]["title"]
    page = (tmp_path / "out_old_out/dashboard_latest.html").read_text("utf-8")
    assert "is NOT playing" not in page
    assert "CHECK IN SLEEPER" in page and "read his status tag" in page
    assert not [a for a in gone["actions"] if a["player_ids"] == ["1945"]]

    # In the IR slot an old IR proves nothing: "could not read", never allowed.
    slot = "8131"                                      # the fixture's IR slot
    was_ir = (last_seen(slot, "IR"),)
    listed_ir = render("listed_ir", {}, edits=was_ir)
    assert [t["tag"] for t in listed_ir["ir_traps"]] == [""]      # the feed says: no tag now
    unread_ir = render("unread_ir", {}, unlisted=(slot,), edits=was_ir)
    assert [(t["id"], t["tag"]) for t in unread_ir["ir_traps"]] == [(slot, "?")]
    page = (tmp_path / "out_unread_ir/dashboard_latest.html").read_text("utf-8")
    assert "Check your IR slot" in page and "lineup is LOCKED" not in page


def test_game_day_reads_the_same_tags_as_the_board(tmp_path, capsys):
    scn = _load("designations_scn2", "scripts/weekly/dashboard_scenarios.py")
    cli = _load("designations_gameday", "scripts/weekly/gameday.py")
    scn.build_scenario(tmp_path, "designations", now=scn.NOW)
    listed = {str(i): ("Out" if i < 90060 else "", "") for i in range(90000, 90400)}
    SH.write_shadow(tmp_path / "season2026", {
        "source": "sleeper", "season": 2026, "week": 3, "players": {},
        "fetched_at": (scn.NOW - timedelta(minutes=5)).isoformat(),
        "tags": listed | {"3198": ("Out", "Knee")}})
    out = tmp_path / "out"
    cli.main(["--cache-root", str(tmp_path), "--owner", "fixture_owner", "--write",
              "--out-dir", str(out), "--archive-root", str(tmp_path / "arch"),
              "--now", scn.NOW.isoformat()])
    assert "injury tags: from the projections feed, at most 25 min old" in capsys.readouterr().out
    text = (out / "gameday_latest.json").read_text("utf-8")
    assert '"injury": "Out"' in text


def test_an_unread_questionable_tag_is_not_a_newly_posted_one():
    from gridiron.openings import KIND_QUESTIONABLE, risk_signal
    rec = {"injury_status": "Questionable"}
    assert risk_signal(rec, None, 16, tags_fresh=True)[0] == KIND_QUESTIONABLE
    assert risk_signal({**rec, tags.UNREAD: "not listed"}, None, 16, tags_fresh=True) is None
