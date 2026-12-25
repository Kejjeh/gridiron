"""An empty slot whose only legal filler is NOT playing (2026-12-04, week 13):
the K slot was empty, the roster's only kicker was on bye, and the Action
Desk's top card said "Fill it with Spencer Shrader (K, 0.00 pts)" — a fill
that still scores 0. The card must say nobody on the roster plays the slot
this week and point at the add that fills it. Invented ids."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

from gridiron.dashboard import build_actions
from gridiron.freshness import SourceFreshness, Status
from gridiron.gating import build_gate
from gridiron.lineup import Player, plan_lineup
from gridiron.projection import Projection, abstain
from gridiron.waivers import RosterCapacity, build_board

UTC = timezone.utc
NOW = datetime(2026, 12, 4, 19, 0, tzinfo=UTC)
SUN = datetime(2026, 12, 6, 18, 0, tzinfo=UTC)
SLOTS = ("QB", "K")


def P(sid, pos, mean, lineup="BENCH", *, bye=False):
    return Player(sid, f"p{sid}", pos, "T", Projection(mean, max(mean * 0.5, 1.5)), lineup,
                  False, "no week-13 game: BYE (the schedule declares it)" if bye else "",
                  "", (), "g" + sid, True, None if bye else SUN)


def _gate():
    return build_gate([SourceFreshness(n, Status.FRESH, NOW, 1, None, "ok") for n in
                       ("sleeper_league", "sleeper_players", "injuries", "schedules")])


def _empty_card(roster, pool):
    board = build_board(roster, pool, ["q"], SLOTS, locks_known=True,
                        capacity=RosterCapacity(0, 3, 3, "3 of 3 active spots used"))
    plan = plan_lineup(roster, ["q"], SLOTS)
    acts = build_actions(plan=plan, board=board, gate=_gate(), now=NOW, slots=SLOTS,
                         snapshot_as_of="2026-12-04 19:00 UTC", roster=roster)
    return next(a for a in acts if a.kind == "empty_slot")


def test_an_empty_slot_whose_only_filler_is_on_bye_says_so_and_names_the_add():
    roster = [P("q", "QB", 18, "START"), P("k", "K", 0.0, bye=True), P("x", "WR", 2)]
    card = _empty_card(roster, [P("lutz", "K", 9.24)])
    assert "Fill it with" not in card.detail
    assert "pk is on bye" in card.detail and "still scores 0" in card.detail
    assert "plutz" in card.detail                       # the add that fills the slot
    assert card.player_ids == ("lutz",)
    assert "nobody on your roster plays K this week" in card.headline


def test_with_no_add_either_it_says_the_slot_stays_empty():
    roster = [P("q", "QB", 18, "START"), P("k", "K", 0.0, bye=True), P("x", "WR", 2)]
    card = _empty_card(roster, [])
    assert "Fill it with" not in card.detail
    assert "no free agent on the board fills K" in card.detail
    assert card.player_ids == ()


def test_a_playing_filler_is_unchanged():
    roster = [P("q", "QB", 18, "START"), P("k", "K", 8.0), P("x", "WR", 2)]
    card = _empty_card(roster, [])
    assert card.detail.startswith("Fill it with pk (K, 8.00 pts)")
    assert card.player_ids == ("k",)


def test_a_bye_is_a_fact_even_when_the_starters_old_tag_could_not_be_read():
    """2026-12-25 review of #61: he was last tagged Out and the feed does not
    list him, so his tag is a check in Sleeper. His bye is not: the card names
    the replacement."""
    def card(projection):
        out = replace(P("q", "QB", 18, "START", bye=True), projection=projection,
                      unconfirmed_tag="Out")
        roster = [out, P("q2", "QB", 15), P("k", "K", 8, "START")]
        acts = build_actions(plan=plan_lineup(roster, ["q", "k"], SLOTS),
                             board=build_board(roster, [], ["q", "k"], SLOTS, locks_known=True),
                             gate=_gate(), now=NOW, slots=SLOTS,
                             snapshot_as_of="2026-12-04 19:00 UTC", roster=roster)
        return next(a for a in acts if "q" in a.player_ids)
    bye = card(Projection(18, 9).withheld("on a bye this week"))
    assert (bye.kind, bye.player_ids) == ("inactive_starter", ("q2", "q"))
    assert card(abstain("not listed")).kind == "verify"
