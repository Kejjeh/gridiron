"""Proactive alerts (owner request 2026-11-29, after the week-11 miss; owner
decision "Build both": a comment on the public Alerts issue AND an ntfy push).

Pins:
  1. the handcuff map names every RB starter's next back, with where he is;
     the workload collapse fires only on a halved snap share in the latest
     game, and names who took the work;
  2. what alerts: a role at risk unless another manager holds the backup; a
     role opening once per vacated role above the weight bar; a free handcuff;
     a trending add only for a player free in this league and in the top N;
     news only on the owner's players or a mapped starter, by ESPN id through
     the crosswalk and by the story's first athlete tag only (rule #3);
  3. every alert names the deadline and a drop to check, never a protected
     player, and never claims or drops anything;
  4. transitions only (rule #8): the issue's own comments are the ledger, so
     a key posted once is never posted again, a feed cannot smuggle a key in,
     the first run posts one quiet baseline, and a stale file is refused;
  5. delivery: the health route names what is missing, the test route sends
     through both channels with no key, ntfy runs only with the secret, and
     the topic is never printed;
  6. the workflow keeps `issues: write` in its own job that installs nothing.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from test_role_risk import GSIS, SLEEPER, THROUGH, WEEK, frame, report

from gridiron import alerts as al
from gridiron import openings as O

ROOT = Path(__file__).resolve().parents[1]
UTC = timezone.utc


# ------------------------------------------------ 1. handcuffs and collapses

def lines(usage=None):
    return O.lines_by_player(frame() if usage is None else usage, through_week=THROUGH)


def test_the_handcuff_map_names_each_starter_s_next_back():
    cuffs = {h.starter.sleeper_id: h for h in
             O.handcuffs(SLEEPER, lines(), report(), week=WEEK, through_week=THROUGH,
                         gsis_of=GSIS.get)}
    assert set(cuffs) == {"kclead", "colead"}, "starters only: 44% is not one"
    kc = cuffs["kclead"]
    assert kc.backup.sleeper_id == "kcback" and kc.runner_up.sleeper_id == "kcthird"
    assert kc.committee == "" and kc.starter.snap_pct == pytest.approx(72.7)
    assert "committee" in cuffs["colead"].committee


def test_a_halved_snap_share_in_the_latest_game_is_a_collapse_and_names_who_took_it():
    hurt = frame(**{"00-kclead": {9: {"offense_pct": .30}},
                    "00-kcback": {9: {"offense_pct": .66}}})
    (c,) = O.workload_collapses(SLEEPER, lines(hurt), {}, week=WEEK, through_week=THROUGH,
                                gsis_of=GSIS.get)
    assert c.starter.sleeper_id == "kclead" and c.last_snap_pct == pytest.approx(30.0)
    assert c.starter.snap_pct == pytest.approx(74.0), "his mean BEFORE that game"
    assert c.backup.sleeper_id == "kcback" and c.backup.snap_pct == pytest.approx(66.0)
    assert c.key == "kclead:wk9"


def test_a_dip_that_is_not_half_is_not_a_collapse():
    # the 2026 week-11 JAX case: 52% before, 43% in the game he was hurt in
    dip = frame(**{"00-kclead": {9: {"offense_pct": .43}}})
    assert O.workload_collapses(SLEEPER, lines(dip), {}, week=WEEK, through_week=THROUGH,
                                gsis_of=GSIS.get) == []


def test_a_collapse_needs_the_latest_week_s_game():
    old = frame(**{"00-kclead": {9: {"offense_pct": .30}}})
    assert O.workload_collapses(SLEEPER, lines(old), {}, week=WEEK + 1,
                                through_week=THROUGH + 1, gsis_of=GSIS.get) == []


def test_the_board_carries_the_map_with_where_each_back_is_and_shows_it():
    from types import SimpleNamespace

    from test_role_risk import P, watch

    from gridiron.dashboard import _handcuff_html
    w = watch([P("kcback", "KC")], holders={"coa": 7})
    by_team = {r["team"]: r for r in w.record()["handcuffs"]}
    assert by_team["KC"]["backup"]["holder"] == "pool"
    assert "FREE AGENT" in by_team["KC"]["backup"]["waiver"]
    assert by_team["COM"]["backup"]["holder"] == "other"
    assert w.record()["handcuffs"][0]["team"] == "KC", "pool backs first"
    html = _handcuff_html(SimpleNamespace(watch=w))
    assert "Handcuff map" in html and "FREE</span> KC" in html
    assert "1 of 2 starters' next backs are free" in html and "not a move" in html


# ----------------------------------------------------------- 2. what alerts

def back(sid, name, holder, snap=40.0, waiver="FREE AGENT until Sun 18:00 UTC"):
    return {"id": sid, "gsis_id": f"00-{sid}", "name": name, "snap_pct": snap,
            "holder": holder, "waiver": waiver}


def record(**watch):
    base = {"generated": "2026-11-29T20:00:00+00:00", "season": 2026, "week": 13,
            "roster": [{"sleeper_id": "m1", "name": "Mine Bench", "lineup": "BENCH"},
                       {"sleeper_id": "m2", "name": "Mine Hurt", "lineup": "BENCH"},
                       {"sleeper_id": "m3", "name": "Mine Starter", "lineup": "START"}],
            "protected_from_drop": [{"sleeper_id": "m2", "name": "Mine Hurt"}],
            "ros": {"players": [{"sleeper_id": "m1", "ros": 20.0},
                                {"sleeper_id": "m2", "ros": 1.0},
                                {"sleeper_id": "m3", "ros": 0.5}]},
            "radar": {"pool": [{"id": "fa1", "name": "Free One", "position": "RB",
                                "team": "JAX"},
                               {"id": "fa2", "name": "Free Two", "position": "WR",
                                "team": "JAX"}]},
            "watch": {"risk": [], "work": [], "handcuffs": [], "collapses": []}}
    base["watch"].update(watch)
    return base


def kinds(alerts):
    return sorted(a.kind for a in alerts)


def test_the_drop_to_check_is_the_lowest_unprotected_bench_line():
    assert "Mine Bench" in al.drop_hint(record())
    rec = record()
    rec["ros"]["players"][0]["ros"] = float("nan")
    assert "your call" in al.drop_hint(rec), "NaN is not a number to rank on"


def test_a_role_at_risk_alerts_unless_another_manager_holds_the_backup():
    risk = {"key": "lead:wk13", "team": "JAX", "starter": back("lead", "Lead", "other"),
            "signal": "Questionable on Sleeper", "backup": back("fa1", "Free One", "pool"),
            "holder": "pool", "waiver": "FREE AGENT until Sun", "committee": ""}
    (a,) = al.build_alerts(record(risk=[risk]), deadline="Deadline: Wed")
    assert a.key == "risk:lead:wk13:pool" and a.priority == al.PRIORITY_HIGH
    assert a.player_id == "fa1" and "Deadline: Wed" in a.lines
    assert any("Mine Bench" in x for x in a.lines), "names a drop to check"
    assert not any("Mine Hurt" in x for x in a.lines), "never a protected player"
    held = dict(risk, holder="other")
    assert al.build_alerts(record(risk=[held])) == []


def test_openings_alert_once_per_vacated_role_and_only_above_the_bar():
    why = ("a role opening at JAX RB: Big Starter (21.5 opportunities a game) is designated "
           "Out (Sleeper); he is #{} on Sleeper's JAX RB depth chart")
    work = [{"id": "fa1", "name": "Free One", "position": "RB", "team": "JAX",
             "kind": "opening", "weight": 2.69, "why": why.format(2)},
            {"id": "fa3", "name": "Free Three", "position": "RB", "team": "JAX",
             "kind": "opening", "weight": 2.69, "why": why.format(3)},
            {"id": "fa4", "name": "Tiny", "position": "TE", "team": "CHI",
             "kind": "opening", "weight": 1.12, "why": "a role opening at CHI TE: x; y"}]
    (a,) = al.build_alerts(record(work=work))
    assert a.key == "opening:JAX:RB:s2026w13"
    assert a.lines[0].startswith("Big Starter (21.5 opportunities a game) is designated Out")
    assert "Free One (he is #2" in a.lines[1] and "Free Three (he is #3" in a.lines[1]


def test_an_opening_names_the_next_man_up_first_even_when_the_board_lists_him_second():
    # The board puts a NEW row above an older one, so within one opening its
    # order is not the depth chart's; the alert (and the player it points at)
    # goes by the row's place behind the vacated role.
    why = "a role opening at SEA RB: Lead (18.5 opportunities a game) is designated Out; he is #{}"
    row = {"position": "RB", "team": "SEA", "kind": "opening", "weight": 2.3}
    work = [{**row, "id": "fa4", "name": "Aaron Fourth", "why": why.format(4), "place": 2},
            {**row, "id": "fa2", "name": "Zed Second", "why": why.format(2), "place": 1}]
    (a,) = al.build_alerts(record(work=work))
    assert a.lines[1] == "Free in your league: Zed Second (he is #2); Aaron Fourth (he is #4)"
    assert a.player_id == "fa2"
    # a record written before `place` existed keeps the order it was written in
    legacy = [{k: v for k, v in w.items() if k != "place"} for w in work]
    (b,) = al.build_alerts(record(work=legacy))
    assert b.player_id == "fa4"


def test_a_free_handcuff_alerts_and_a_held_one_does_not():
    cuff = {"team": "JAX", "starter": back("lead", "Lead", "other", 70.0), "starter_opps": 20,
            "backup": back("fa1", "Free One", "pool", 25.0), "committee": ""}
    (a,) = al.build_alerts(record(handcuffs=[cuff]))
    assert a.kind == "handcuff" and a.priority == al.PRIORITY_LOW
    assert a.key == "handcuff:s2026:fa1:lead", "once a season per pair"
    held = dict(cuff, backup=back("fa1", "Free One", "other"))
    assert al.build_alerts(record(handcuffs=[held])) == []


def opening(week, *vacated, team="JAX"):
    work = [{"id": "fa1", "name": "Free One", "position": "RB", "team": team,
             "kind": "opening", "weight": 2.69, "why": "a role opening at JAX RB: x; he is #2"}]
    rec = record(work=work, vacated={"JAX:RB": list(vacated)})
    (a,) = al.build_alerts({**rec, "week": week})
    return a


def test_an_opening_posts_once_while_the_same_player_is_out_not_once_a_week():
    # Live defect (2026 weeks 12-16): the key carried the board's week, so 27
    # of the 60 openings on the Alerts issue were the same player's same
    # absence, sent again when the week rolled over (rule #8).
    first = opening(13, "lead:wk12")
    assert first.key == "opening:JAX:RB:s2026:lead:wk12"
    sent = al.sent_keys([al.comment_body([first], built="x")])
    assert al.new_alerts([opening(14, "lead:wk12")], sent) == [], "a new week is not news"
    # ruled out in the game whose box score landed after the alert: his last
    # line moves on one week, and it is still the same absence
    assert al.new_alerts([opening(14, "lead:wk13")], sent) == []


def test_a_second_absence_or_a_second_player_at_the_role_is_news():
    sent = {"opening:JAX:RB:s2026:lead:wk12"}
    again = opening(16, "lead:wk15")                       # he came back, and is out again
    assert al.new_alerts([again], sent) == [again]
    # another back goes down the SAME week: the weekly key hid this one
    both = opening(13, "lead:wk12", "next:wk12")
    assert al.new_alerts([both], sent) == [both]
    # one comment records both players, so either alone is old from then on
    sent |= al.sent_keys([al.comment_body([both], built="x")])
    assert "opening:JAX:RB:s2026:next:wk12" in sent
    assert al.new_alerts([both, opening(14, "next:wk12")], sent) == []


def test_an_opening_joins_its_departures_across_team_spellings_and_old_records():
    w = [{"id": "fa1", "name": "Free One", "position": "WR", "team": "LAR",
          "kind": "opening", "weight": 2.0, "why": "a role opening at LA WR: x; y"}]
    (a,) = al.build_alerts(record(work=w, vacated={"LA:WR": ["77:wk12"]}))
    assert a.key == "opening:LAR:WR:s2026:77:wk12"
    (b,) = al.build_alerts(record(work=w))                 # a record without the block
    assert b.key == "opening:LAR:WR:s2026w13"


def test_a_collapse_alert_says_the_cause_is_not_known():
    c = {"key": "lead:wk12", "week": 12, "team": "JAX", "last_snap_pct": 30.0,
         "starter": back("lead", "Lead", "other", 74.0),
         "backup": back("fa1", "Free One", "pool", 66.0), "committee": ""}
    (a,) = al.build_alerts(record(collapses=[c]))
    assert a.key == "collapse:lead:wk12:pool" and a.priority == al.PRIORITY_HIGH
    assert "not known from box scores" in a.lines[0] and "FREE in your league" in a.lines[1]


def test_alert_times_are_eastern_like_the_deadline_beside_them():
    """2026-12-24: one alert read "until Fri 25 Dec 18:00 UTC" two lines above
    "Deadline: ... 03:20 AM ET"; the first is 1 PM for the owner."""
    built = datetime(2026, 12, 24, 9, 28, tzinfo=UTC)
    assert al.eastern("free until Fri 25 Dec 18:00 UTC (his game)", built) \
        == "free until Fri 25 Dec 01:00 PM ET (his game)"
    assert al.eastern("until Sat 26 Dec 01:15 UTC", built) == "until Fri 25 Dec 08:15 PM ET"
    assert al.eastern("since Wed 21 Oct 07:20 UTC", built) == "since Wed 21 Oct 03:20 AM ET", \
        "October is on daylight time"
    assert al.eastern("until Sun 03 Jan 18:00 UTC", built) == "until Sun 03 Jan 01:00 PM ET", \
        "2027's January"
    for odd in ("Mon 25 Dec 18:00 UTC", "Fri 31 Feb 18:00 UTC", "2026-12-24 09:28 UTC"):
        assert al.eastern(odd, built) == odd, "not a date that fits: left in UTC, never guessed"
    assert al.eastern("Fri 25 Dec 18:00 UTC", None) == "Fri 25 Dec 18:00 UTC"


def test_every_alert_line_goes_out_in_eastern():
    rec = record(handcuffs=[{"team": "JAX", "starter": back("lead", "Lead", "other"),
                             "starter_opps": 20,
                             "backup": back("fa1", "Free One", "pool",
                                            waiver="a FREE AGENT until Sun 29 Nov 18:00 UTC")}])
    (a,) = al.build_alerts(rec)
    assert "a FREE AGENT until Sun 29 Nov 01:00 PM ET" in a.lines
    assert not any("UTC" in x for x in a.lines)


def test_trending_alerts_only_for_free_agents_in_this_league_and_the_top_n():
    trending = [{"player_id": "rostered", "count": 300000},
                {"player_id": "fa2", "count": 200000}] + \
        [{"player_id": f"x{i}", "count": 1000} for i in range(al.TREND_TOP)] + \
        [{"player_id": "fa1", "count": 10}]
    (a,) = al.build_alerts(record(), trending=trending)
    assert a.key == "trending:fa2:s2026w13" and "Trending add #2" in a.title
    assert "200,000 Sleeper adds" in a.lines[0]


def news_payload(*articles):
    return {"articles": list(articles)}


def article(aid, headline, *espn_ids, description=""):
    return {"id": aid, "headline": headline, "description": description,
            "links": {"web": {"href": f"https://espn.example/{aid}"}},
            "categories": [{"type": "team", "teamId": 1}] +
                          [{"type": "athlete", "athleteId": e} for e in espn_ids]}


XWALK = {"100": "m3", "200": "lead", "300": "m1"}


def test_news_reads_the_first_athlete_tag_by_id_and_needs_an_injury_phrase():
    parsed = al.parse_news(news_payload(
        article(1, "Starter carted off, won't return", 200, 300),
        article(2, "Five takeaways from Sunday", 100),
        article(3, "Unknown player ruled out", 999),
        article(4, "Backup to start with star in concussion protocol", 999, 100)),
        espn_to_sleeper=XWALK)
    assert [(a["id"], a["sleeper_ids"]) for a in parsed] == [("1", ["lead"])], \
        "no phrase, no crosswalk id, or only a mention: nothing"


def test_news_is_kept_only_for_the_owner_s_players_and_mapped_starters():
    cuff = {"team": "JAX", "starter": back("lead", "Lead", "other"), "starter_opps": 20,
            "backup": back("fa1", "Free One", "pool")}
    parsed = al.parse_news(news_payload(
        article(1, "Lead back carted, won't return", 200),
        article(2, "Mine Starter ruled out", 100),
        article(3, "Somebody else ruled out", 300)), espn_to_sleeper={**XWALK, "300": "zz"})
    items = al.news_items(parsed, record(handcuffs=[cuff]))
    assert [(n.article_id, n.free_backup) for n in items] == [("1", True), ("2", False)]
    assert "Free One" in items[0].where and "your roster" in items[1].where
    (a, b) = al.build_alerts(record(handcuffs=[]), news=items)
    assert a.key == "news:1" and a.priority == al.PRIORITY_HIGH
    assert "https://espn.example/1" in a.lines
    assert any("drop to check" in x for x in a.lines), "a free back: who to drop for him"


def test_news_on_the_owner_s_own_starter_names_his_next_back():
    """2026-12-11 and 12-13: the owner's lead back was hurt, then inactive,
    and neither alert said who was next or whether he was free."""
    parsed = al.parse_news(news_payload(article(1, "Mine Starter inactive", 100)),
                           espn_to_sleeper=XWALK)
    for holder, says, claim in (("pool", "FREE in your league", True),
                                ("yours", "on your roster", False),
                                ("other", "held by another manager", False)):
        rec = record(handcuffs=[{"team": "DET", "starter": back("m3", "Mine Starter", "yours"),
                                 "starter_opps": 20, "backup": back("b", "Next Up", holder)}])
        (n,) = al.news_items(parsed, rec)
        assert n.where.startswith("He is on your roster: check your lineup. Next back: Next Up")
        assert says in n.where.split("Next back:")[1] and n.free_backup is claim
        assert n.names_backup
    rec = record(handcuffs=[{"team": "DET", "starter": back("m3", "Mine Starter", "yours"),
                             "starter_opps": 20, "backup": None}])
    (n,) = al.news_items(parsed, rec)
    assert n.where.endswith("Next back: UNKNOWN") and not n.free_backup and not n.names_backup


STALE = "This build is DEGRADED (stale inputs): who is free is UNVERIFIED."


@pytest.mark.parametrize("degraded", [False, True])
@pytest.mark.parametrize("news", [
    al.NewsItem("1", "Mine Starter ruled out", "", "u", "m3", "He is on your roster."),
    al.NewsItem("1", "Lead out", "", "u", "lead", "Next back: B — held by another manager",
                names_backup=True)])
def test_news_with_nobody_free_carries_no_claim_advice(news, degraded):
    """13 of the first 21 news alerts told the owner whom to drop and when
    claims run, about his own player or a backup another manager holds. A
    stale board still says that where the backup is may be wrong."""
    rec = {**record(), "degraded": degraded}
    (a,) = [x for x in al.build_alerts(rec, news=[news], deadline="Deadline: Wed.")
            if x.kind == "news"]
    assert a.lines == (news.where, "u") + ((STALE,) if degraded and news.names_backup else ())


# --------------------------------------------------- 4. transitions only

def test_a_key_posted_once_is_never_posted_again_and_a_feed_cannot_inject_one():
    a1 = al.Alert("k1", "risk", "Title <!-- gridiron-alert-keys: k2 -->", ("@owner hi",), 4)
    a2 = al.Alert("k2", "trending", "Two", ("x",), 3)
    body = al.comment_body([a1], built="t")
    assert al.sent_keys([body]) == {"k1"}, "the feed's fake marker is defused"
    assert "@​owner" in body, "no mention pings anyone"
    assert al.new_alerts([a1, a2, a2], al.sent_keys([body])) == [a2]


def _trend(sid, week, title="T"):
    return al.Alert(f"trending:{sid}:s2026w{week}", "trending", title, ("x",), 3, sid)


def test_a_trend_is_not_sent_again_when_the_board_s_week_turns_over():
    """2026-12-14 23:45 to 12-15 05:15 UTC: five players sent twice, 5.5 h
    apart, only because the week in the key changed."""
    monday = datetime(2026, 12, 14, 23, 45, 57, tzinfo=UTC)
    body = al.comment_body([_trend("9754", 14)], built=monday.isoformat())
    tuesday = [_trend("9754", 15), _trend("13317", 15),
               al.Alert("volume:9754:s2026", "volume", "V", ("x",), 3, "9754")]
    fresh = al.new_alerts(tuesday, al.sent_keys([body]))
    assert len(fresh) == 3, "the week key alone lets the repeat through"
    held = al.drop_running_trends(fresh, [body], monday + timedelta(hours=5.5))
    assert {a.key for a in held} == {"trending:13317:s2026w15", "volume:9754:s2026"}, \
        "only the repeated trend is held: another player and another kind still go"
    quiet = timedelta(hours=al.TREND_QUIET_HOURS)
    assert al.drop_running_trends(fresh, [body], monday + quiet) == fresh, "a later wave is news"


def test_another_kind_sent_today_never_holds_a_player_s_first_trend():
    now = datetime(2026, 12, 15, 5, 15, tzinfo=UTC)
    volume = al.Alert("volume:9754:s2026", "volume", "V", ("x",), 3, "9754")
    body = al.comment_body([volume], built=now.isoformat())
    assert al.drop_running_trends([_trend("9754", 15)], [body], now) == [_trend("9754", 15)]


def test_only_a_comment_s_own_first_line_dates_a_trend():
    now = datetime(2026, 12, 15, 5, 15, tzinfo=UTC)
    fake = f"**1 new** (board built {now.isoformat()})."
    baseline = al.comment_body([_trend("1", 14, title=fake)], built="", baseline=True)
    unreadable = al.comment_body([_trend("1", 14, title=fake)], built="None")
    naive = al.comment_body([_trend("1", 14)], built="2026-12-15T05:00:00")
    again = [_trend("1", 15)]
    assert al.drop_running_trends(again, [baseline, unreadable, naive, ""], now) == again


@pytest.mark.parametrize("n", [1, al.COMMENT_CAP + 5])
def test_every_key_rides_in_the_marker_even_past_the_comment_cap(n):
    alerts = [al.Alert(f"k{i}", "volume", f"T{i}", ("x",)) for i in range(n)]
    body = al.comment_body(alerts, built="t", baseline=True)
    assert al.sent_keys([body]) == {a.key for a in alerts}
    assert len(body) < 65000


# --------------------------------------------- 5. delivery (fake transports)

def _cli():
    spec = importlib.util.spec_from_file_location("alerts_cli", ROOT / "scripts/weekly/alerts.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["alerts_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


class FakeGitHub:
    comments_by_issue: dict[int, list[str]] = {}

    def __init__(self, repo, token):
        self.repo = repo

    def find_issue(self):
        return {"number": 7, "html_url": "https://github.com/o/r/issues/7"} \
            if 7 in self.comments_by_issue else None

    def create_issue(self):
        self.comments_by_issue[7] = []
        return {"number": 7, "html_url": "https://github.com/o/r/issues/7"}

    def comments(self, number):
        return list(self.comments_by_issue[number])

    def comment(self, number, body):
        self.comments_by_issue[number].append(body)


@pytest.fixture
def cli(monkeypatch, tmp_path):
    mod = _cli()
    FakeGitHub.comments_by_issue = {}
    monkeypatch.setattr(mod.al, "GitHub", FakeGitHub)
    sent = []

    class Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout=None):
        sent.append(req)
        return Resp()
    monkeypatch.setattr(mod.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(mod, "_ntfy_topic", lambda: "")
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    mod.sent = sent
    mod.tmp = tmp_path
    return mod


def title(req):
    import base64
    raw = req.headers["Title"]
    assert raw.startswith("=?UTF-8?B?") and raw.endswith("?=")
    return base64.b64decode(raw[10:-2]).decode("utf-8")


def write_alerts(path, alerts, age=timedelta(0)):
    path.write_text(json.dumps({
        "generated": (datetime.now(UTC) - age).isoformat(), "record_generated": "r",
        "alerts": [a.record() for a in alerts]}), encoding="utf-8")
    return str(path)


def test_the_first_run_is_one_quiet_baseline_then_only_new_keys_post(cli, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_ntfy_topic", lambda: "secret-topic")
    f = cli.tmp / "a.json"
    a1, a2 = al.Alert("k1", "risk", "One", ("x",), 4), al.Alert("k2", "volume", "Two", ("y",))
    assert cli.main(["post", "--alerts", write_alerts(f, [a1])]) == 0
    (first,) = FakeGitHub.comments_by_issue[7]
    assert "Alerts are live" in first and al.sent_keys([first]) == {"k1"}
    assert title(cli.sent[-1]) == "Gridiron alerts are live", "baseline: one quiet push"
    assert cli.main(["post", "--alerts", write_alerts(f, [a1, a2])]) == 0
    assert len(FakeGitHub.comments_by_issue[7]) == 2
    assert al.sent_keys(FakeGitHub.comments_by_issue[7][1:]) == {"k2"}
    assert title(cli.sent[-1]) == "Two"
    assert cli.sent[-1].full_url == "https://ntfy.sh/secret-topic"
    assert cli.main(["post", "--alerts", write_alerts(f, [a1, a2])]) == 0
    assert len(FakeGitHub.comments_by_issue[7]) == 2, "nothing new: no comment"
    assert "secret-topic" not in capsys.readouterr().out, "the topic is never printed"


def test_the_post_route_holds_a_trend_sent_hours_ago(cli, capsys):
    built = (datetime.now(UTC) - timedelta(hours=5)).isoformat()
    FakeGitHub.comments_by_issue[7] = [al.comment_body([_trend("9754", 14)], built=built)]
    f = cli.tmp / "a.json"
    assert cli.main(["post", "--alerts", write_alerts(f, [_trend("9754", 15)])]) == 0
    assert len(FakeGitHub.comments_by_issue[7]) == 1, "no comment for the same trend"
    assert "1 trending add(s) held" in capsys.readouterr().out
    assert cli.main(["post", "--alerts", write_alerts(
        f, [_trend("9754", 15), _trend("1", 15)])]) == 0
    assert al.sent_keys(FakeGitHub.comments_by_issue[7][1:]) == {"trending:1:s2026w15"}


@pytest.mark.parametrize("week,season_type,over", [
    (17, "regular", False), (17, "", False), (18, "regular", True), (18, "", True),
    (1, "post", True), (1, "off", True),
    # August: next season's pre-season is not the end of one, and an
    # unrecognised word during the final must not silence every alert.
    (1, "pre", False), (17, "a_new_word", False)])
def test_after_the_league_s_last_week_one_closing_alert_replaces_all_others(
        cli, monkeypatch, week, season_type, over):
    """Week 18 and the NFL playoffs: the fantasy final was week 17, and every
    alert would still name a claim deadline and a player to drop."""
    monkeypatch.setattr(cli, "_season_type", lambda season: season_type)
    monkeypatch.setattr(cli, "_get_json", lambda *a, **k: pytest.fail("no feed after the season")
                        if over else [])
    monkeypatch.setattr(cli, "_espn_to_sleeper", lambda season: {})
    cuff = {"team": "JAX", "starter": back("lead", "Lead", "other"), "starter_opps": 20,
            "backup": back("fa1", "Free One", "pool")}
    rec, out = cli.tmp / "r.json", cli.tmp / "a.json"
    rec.write_text(json.dumps({**record(handcuffs=[cuff]), "week": week}), encoding="utf-8")
    assert cli.main(["build", "--record", str(rec), "--out", str(out), "--fetch"]) == 0
    got = [a["key"] for a in json.loads(out.read_text(encoding="utf-8"))["alerts"]]
    assert got == (["season-over:s2026"] if over else ["handcuff:s2026:fa1:lead"])


def test_the_season_type_comes_from_the_cached_snapshot_and_missing_is_unknown(
        cli, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from gridiron import ingest as ing
    monkeypatch.setattr(ing, "RESEARCH_CACHE", tmp_path)
    assert cli._season_type(2026) == ""
    man = SimpleNamespace(read_json=lambda name: {"state": {"season_type": "post", "week": 1}}
                          if name == "sleeper_league" else None)
    monkeypatch.setattr(ing.Manifest, "load", lambda directory, season: man)
    assert cli._season_type(2026) == "post"


def test_without_the_secret_only_the_issue_is_used(cli, capsys):
    f = cli.tmp / "a.json"
    assert cli.main(["post", "--alerts", write_alerts(f, [al.Alert("k", "risk", "T", ())])]) == 0
    assert cli.sent == [] and "ntfy: OFF" in capsys.readouterr().out


def test_a_stale_alerts_file_is_refused(cli):
    f = cli.tmp / "a.json"
    assert cli.main(["post", "--alerts", write_alerts(
        f, [al.Alert("k", "risk", "T", ())], age=timedelta(hours=al.MAX_AGE_HOURS + 1))]) == 2
    assert FakeGitHub.comments_by_issue == {}


def test_the_test_route_sends_through_both_channels_and_records_no_key(cli, monkeypatch):
    monkeypatch.setattr(cli, "_ntfy_topic", lambda: "secret-topic")
    assert cli.main(["post", "--test"]) == 0
    (body,) = FakeGitHub.comments_by_issue[7]
    assert "Gridiron alert test" in body and al.sent_keys([body]) == set()
    assert title(cli.sent[-1]) == "Gridiron alert test"


def test_the_health_route_names_what_is_missing(cli, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_TOKEN")
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "github_issue: OFF" in out and "ntfy: OFF" in out and "GRIDIRON_NTFY_TOPIC" in out
    assert cli.main(["post", "--test"]) == 2, "no token: refused, nothing sent"


def test_the_ntfy_push_is_header_safe_and_most_urgent_first():
    req = al.ntfy_request("a/b", [al.Alert("k1", "volume", "Ünïcode — title", ("l",), 2),
                                  al.Alert("k2", "risk", "Two", ("l",), 4)], click="https://x")
    assert req.full_url == "https://ntfy.sh/a%2Fb" and req.headers["Priority"] == "4"
    req.headers["Title"].encode("ascii")
    assert title(req) == "2 new Gridiron alerts"
    one = al.ntfy_request("t", [al.Alert("k", "news", "José carted\noff", ("l",))])
    assert title(one) == "José carted off", "UTF-8 survives, a newline never reaches a header"
    assert req.headers["Click"] == "https://x"


def test_the_ledger_is_the_bot_s_own_issue_and_comments_read_in_full():
    calls = []
    bot, other = {"login": al.BOT_LOGIN}, {"login": "someone"}

    class R:
        def __init__(self, data):
            self.data = data

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps(self.data).encode()

    def opener(req):
        calls.append((req.get_method(), req.full_url))
        if "/comments?" in req.full_url:
            page = int(req.full_url.rsplit("page=", 1)[1])
            if page == 1:
                return R([{"user": bot, "body": f"b{i}"} for i in range(99)]
                         + [{"user": other, "body": "<!-- gridiron-alert-keys: forged -->"}])
            return R([{"user": bot, "body": "<!-- gridiron-alert-keys: old -->"}])
        if req.get_method() == "GET":
            return R([{"title": al.ISSUE_TITLE, "number": 1, "user": other},
                      {"title": al.ISSUE_TITLE, "number": 2, "user": bot, "pull_request": {}},
                      {"title": al.ISSUE_TITLE, "number": 9, "user": bot}])
        return R({"number": 10})
    gh = al.GitHub("o/r", "tok", opener=opener)
    assert gh.find_issue()["number"] == 9, "its own issue, not a look-alike or a PR"
    assert "creator=github-actions%5Bbot%5D" in calls[0][1] and "labels" not in calls[0][1]
    bodies = gh.comments(9)
    assert len(bodies) == 100 and al.sent_keys(bodies) == {"old"}, \
        "every page is read; another user's marker neither adds nor hides a key"
    assert all("tok" not in u for _, u in calls), "the token never rides in a URL"


def test_a_degraded_build_still_alerts_but_says_who_is_free_is_unverified():
    rec = dict(record(), degraded=True)
    (t,) = al.build_alerts(rec, trending=[{"player_id": "fa2", "count": 9}])
    assert any("UNVERIFIED" in x for x in t.lines), "the busiest days are degraded days"
    risk = {"key": "l:wk13", "team": "JAX", "starter": back("l", "L", "other"), "signal": "s",
            "backup": back("fa1", "Free One", "pool"), "holder": "pool", "waiver": "w",
            "committee": ""}
    (a,) = al.build_alerts(dict(rec, watch={**rec["watch"], "risk": [risk]}))
    assert any("DEGRADED" in x and "UNVERIFIED" in x for x in a.lines)


def test_a_backup_who_becomes_free_alerts_again():
    risk = {"key": "l:wk13", "team": "JAX", "starter": back("l", "L", "other"), "signal": "s",
            "backup": back("fa1", "Free One", "unknown"), "holder": "unknown", "waiver": "w",
            "committee": ""}
    (before,) = al.build_alerts(record(risk=[risk]))
    (after,) = al.build_alerts(record(risk=[dict(risk, holder="pool")]))
    assert al.new_alerts([after], {before.key}) == [after]


def test_news_phrases_are_whole_words():
    parsed = al.parse_news(news_payload(
        article(1, "Uninjured starter talks to his attorney", 200),
        article(2, "Starter injured, placed on IR", 200)), espn_to_sleeper=XWALK)
    assert [a["id"] for a in parsed] == ["2"]


def test_an_empty_first_run_still_marks_the_baseline(cli):
    f = cli.tmp / "a.json"
    assert cli.main(["post", "--alerts", write_alerts(f, [])]) == 0
    assert cli.main(["post", "--alerts", write_alerts(f, [al.Alert("k", "risk", "T", ())])]) == 0
    first, second = FakeGitHub.comments_by_issue[7]
    assert "Alerts are live" in first and "Alerts are live" not in second


# ------------------------------------------------------------ 6. workflow

def _section(text: str, start: str, end: str | None = None) -> str:
    body = text.split(start, 1)[1]
    return start + (body.split(end, 1)[0] if end else body)


def test_issues_write_lives_only_in_the_notify_job_which_installs_nothing():
    # text, not YAML: CI installs no YAML parser (the same as test_publication)
    wf = (ROOT / ".github/workflows/dashboard-artifact.yml").read_text(encoding="utf-8")
    top = _section(wf, "\npermissions:", "\nconcurrency:")
    assert top.strip() == "permissions:\n  contents: read"
    render = _section(wf, "\n  render:", "\n  publish:")
    notify = _section(wf, "\n  notify:")
    assert "permissions:" not in render
    assert "    permissions:\n      contents: read\n      issues: write\n" in notify
    assert sum(1 for ln in wf.splitlines() if ln.strip() == "issues: write") == 1
    assert "pip install" not in notify and "requirements" not in notify
    assert "GRIDIRON_NTFY_TOPIC: ${{ secrets.GRIDIRON_NTFY_TOPIC }}" in notify
    build = _section(render, "      - name: Build proactive alerts", "\n\n")
    assert "continue-on-error: true" in build and "alerts.py build --fetch" in build
    cond = _section(notify, "    if: >-", "    runs-on:")
    assert "inputs.week == ''" in cond, "a past-week re-render posts nothing"
