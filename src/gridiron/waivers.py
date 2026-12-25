"""Available-player upgrades with an explicit drop.

The waiver question is never "who is the best free agent". It is "does
adding this player and dropping THAT one make my legal lineup better", and
the drop is half of the decision (rule #7: log the rejected side). So every
upgrade here names three things: the player to add, the player to drop, and
the change in this week's best legal lineup that the pair produces.

Replacement level is forward-looking and pool-shaped (QUANT_FOUNDATIONS
§6.1): the value of a pickup is measured against the lineup he would
actually enter, never against a season-total rank.

One kind of pickup is an UPGRADE here, and only one: the pair makes this
week's best legal lineup score more (`lineup_gain` > 0), and the card names
the starter it displaces and the roster player it costs. A pair that leaves
the lineup unchanged is not an upgrade, however large the raw difference
between the two players' projections — a backup QB projecting 17 does not
make a bench WR projecting 3 "worth 14 less", because the QB would sit
behind the starter and the WR is a different position. Raw points across
positions do not measure roster utility, and a same-position gap on the
bench is not a long-term upgrade either without a rest-of-season model this
repo does not have (rule #5). So the lineup-unchanged cases are split:

  * WATCHLIST — an available player projecting above the cheapest droppable
    roster player at the SAME position this week. Research, never a ranked
    recommendation: the note says the lineup would not change and that any
    future value (byes, injuries) is unpriced here.
  * COVERAGE — a position at which the roster has no droppable player to
    compare against (one locked starter and nothing behind him, say). The
    board says so and compares nothing; it does not convert "he would be
    the backup" into a number.

Every upgrade also carries its feasible ALTERNATIVE drops with the gain each
would produce, so two pickups that both want the same cheapest drop can be
shown as the either/or they are rather than as two moves that can both be
made.

The RADAR (`WaiverBoard.candidates`) is the same evaluation written down for
EVERY projected player in the pool, not only the ones that clear a bar, so
the page can show the whole comparison the owner would otherwise make by
hand: each candidate carries one verdict — LINEUP, RESEARCH, COVERAGE,
BELOW (projects at or below the cheapest droppable player at his position;
lineup unchanged), LOCKED (his game this week has started), UNKNOWN (his
kickoff could not be established) or UNRANKED (projected, but under the
per-position evaluation cap) — with the reason, and the like-for-like
comparator where one exists. Verdicts are this week's only. A candidate the
projection abstains on is counted as missing evidence and never listed with
a number.

Two things this module refuses to pretend to know, because getting either
wrong costs a real roster spot:

**A player who scores 0 this week is not worth 0.** A bye, an IR stint, an
Out designation — each produces a withheld 0.0 projection, and ranking the
drop candidates by projected points therefore put the owner's injured RB1 at
the top of the "cheapest to lose" list, ahead of a healthy backup projecting
4. Temporary absence is not zero roster value. Pricing those players properly
needs a rest-of-season model, which does not exist here and is not going to
be invented inline (rule #5: nothing ships without beating the baseline
out-of-sample). So they are PROTECTED: excluded from automatic drop
suggestions and listed separately with the reason, for a human to price.

**Not on a roster is not the same as addable now.** The cached league
snapshot proves one thing — this id appears on no roster's `players` list at
the snapshot's as-of. It does not say whether the player is a free agent or
sitting on waivers, when he was dropped, or whether a claim is already in on
him. The snapshot carries this league's last three transaction legs
(`SleeperReadOnly.recent_transactions`, read by `gridiron.notable`), which
date a recent drop; the waiver clock itself and pending claims are not in
them. So eligibility is reported as UNVERIFIED with its evidence and the
league's own waiver configuration, and no upgrade on this board ever says
"add now" (rule #11: no accessor makes the wrong call easy).

Also not modelled, and said so on the page: FAAB pricing (§7 is UNVERIFIED)
and rest-of-season value beyond this week's projection. A pickup whose player
has no projection is listed as unevaluated, never ranked.

The pool is built from ids only. A player is "available" when his Sleeper id
is on no roster in the league snapshot; his projection anchors on the
crosswalk's gsis id (rule #3). Names are display only.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from gridiron.ids import Crosswalk, is_dst_id, normalize_id
from gridiron.league_config import (
    WAIVER_BUDGET, WAIVER_CLEAR_DAYS, WAIVER_TYPE,
)
from gridiron.lineup import Player, eligible, plan_lineup
from gridiron.projection import PROJECTABLE, Projection

#: How many candidates per position are evaluated for a lineup change.
#: Enough that a real upgrade is never missed; bounded so the page stays
#: readable and the archive stays small.
CANDIDATES_PER_POSITION = 12


def available_ids(players: Mapping[str, Mapping[str, object]],
                  rosters: Iterable[Mapping[str, object]], *,
                  include_defense: bool = False) -> tuple[str, ...]:
    """Sleeper ids of active, teamed, projectable-position players held by
    NO roster in the league. Team defenses are included only when the caller
    can project them (`include_defense`, the advanced model's DEF part);
    otherwise an unknown value would be compared as if it were a number."""
    held: set[str] = set()
    for r in rosters:
        for sid in (r.get("players") or []):
            held.add(normalize_id(sid))
    out = []
    for sid, rec in players.items():
        sid = normalize_id(sid)
        if not sid or sid in held:
            continue
        rec = rec or {}
        pos = str(rec.get("position") or "").upper()
        if is_dst_id(sid) or pos in ("DEF", "DST"):
            if include_defense and is_dst_id(sid):
                out.append(sid)
            continue
        if pos not in PROJECTABLE:
            continue
        if not rec.get("team"):
            continue
        if str(rec.get("status") or "Active") != "Active":
            continue
        out.append(sid)
    return tuple(sorted(out))


@dataclass(frozen=True)
class Upgrade:
    """An add/drop pair that improves THIS WEEK's best legal lineup.

    `lineup_gain` is always > 0 for an Upgrade the board emits. `depth_gain`
    is kept for the archive (older records carry it) and is the raw
    difference between the two players' projections; it ranks nothing and
    is never a reason to list a pair.
    """

    add: Player
    #: Who leaves the roster, or None for an add with NO drop (a verified
    #: open active roster spot, see `roster_capacity`).
    drop: Player | None
    lineup_gain: float          # Δ best legal lineup points this week
    depth_gain: float           # add.value - drop.value; informational only
    slot: str                   # the slot the pickup would enter, or ""
    displaces: Player | None    # who leaves the lineup (may be the drop)
    #: Other droppable players this pickup would still improve the lineup
    #: with, and by how much — (drop, lineup_gain), best first, excluding
    #: `drop`. Empty means the named drop is the only feasible one.
    alternatives: tuple[tuple[Player, float], ...] = field(default=())
    #: "" when dropping `drop` is known to be allowed now; otherwise the exact
    #: check the owner must make in Sleeper first (see `drop_rule`). A move
    #: whose drop carries a check is conditional on it, never executable.
    drop_check: str = ""
    #: "" when the roster's open-spot count is known; otherwise the check
    #: that decides whether this pickup needs its drop at all.
    capacity_check: str = ""

    @property
    def kind(self) -> str:
        return "lineup" if self.lineup_gain > 0 else "none"

    def describe(self) -> str:
        who = (f", displacing {self.displaces.name} ({self.displaces.position})"
               if self.displaces is not None and (self.drop is None or
                                                  self.displaces.sleeper_id != self.drop.sleeper_id)
               else "")
        cost = (f"drop {self.drop.name} ({self.drop.position}, {self.drop.value:.2f})"
                if self.drop is not None else "no drop (open roster spot)")
        return (f"add {self.add.name} ({self.add.position}, {self.add.value:.2f}), "
                f"{cost}: best lineup {self.lineup_gain:+.2f} pts via {self.slot}{who}")


@dataclass(frozen=True)
class Watch:
    """An available player worth a look, with no move attached.

    `versus` is the cheapest droppable roster player at the SAME position;
    the comparison is like for like and this week only. Nothing here says
    add or drop: the lineup would not change, and what the player is worth
    beyond this week is not priced.
    """

    add: Player
    versus: Player
    gap: float                  # add.value - versus.value, this week

    def describe(self) -> str:
        return (f"{self.add.name} ({self.add.position}, {self.add.value:.2f} this week) "
                f"projects {self.gap:+.2f} above your cheapest droppable {self.versus.position}, "
                f"{self.versus.name} ({self.versus.value:.2f}); the lineup would not change "
                f"and his value after this week is not priced here")


#: Radar verdicts. Every projected pool player gets exactly one.
LINEUP, RESEARCH, COVERAGE, BELOW = "LINEUP", "RESEARCH", "COVERAGE", "BELOW"
LOCKED, UNKNOWN, UNRANKED = "LOCKED", "UNKNOWN", "UNRANKED"
VERDICTS = (LINEUP, RESEARCH, COVERAGE, BELOW, LOCKED, UNKNOWN, UNRANKED)


@dataclass(frozen=True)
class Candidate:
    """One projected pool player, compared against the roster THIS WEEK.

    `verdict` says what the comparison found; `reason` says why in words.
    Only a LINEUP candidate carries a drop, a slot and a displaced starter,
    and its `lineup_gain` is > 0. A RESEARCH or BELOW candidate carries the
    same-position comparator (`versus`) and the raw gap; a COVERAGE one has
    no comparator at all. Nothing here prices a player beyond this week.
    """

    add: Player
    verdict: str
    reason: str
    lineup_gain: float = 0.0
    drop: Player | None = None
    slot: str = ""
    displaces: Player | None = None
    alternatives: tuple[tuple[Player, float], ...] = field(default=())
    versus: Player | None = None
    gap: float | None = None
    drop_check: str = ""
    capacity_check: str = ""

@dataclass(frozen=True)
class PositionCoverage:
    """How much of the pool at one position the board actually looked at."""

    position: str
    pool: int                 # unrostered, active, teamed players at this position
    projected: int            # ...with a usable projection
    evaluated: int            # ...compared against the lineup (movable, under the cap)
    unprojected: int          # missing evidence: no projection, never ranked
    locked: int               # projected, but his game this week has started
    unknown_lock: int         # projected, but his kickoff could not be established

    def record(self) -> dict:
        return {"position": self.position, "pool": self.pool, "projected": self.projected,
                "evaluated": self.evaluated, "unprojected": self.unprojected,
                "locked": self.locked, "unknown_lock": self.unknown_lock}


@dataclass(frozen=True)
class Eligibility:
    """What the cache can and cannot prove about adding this player.

    Never "addable". The snapshot proves absence from every roster at one
    instant; the waiver clock and pending claims are not in any feed this
    repo reads (a recent drop is: `gridiron.notable`).
    """

    state: str                        # always "UNVERIFIED" from cache alone
    basis: tuple[str, ...]            # what IS supported, each line sourced
    verify: str                       # the exact check the owner must make

    def describe(self) -> str:
        return f"{self.state} — " + "; ".join(self.basis) + f". {self.verify}"


#: The league's own waiver configuration (rule #1: VERIFIED constants, read
#: from the live league object). It describes the LEAGUE, never this player's
#: individual waiver clock — the page has to keep saying which one it means.
WAIVER_RULE = (
    f"league waivers are {WAIVER_TYPE.upper()} with a {WAIVER_BUDGET}-unit budget "
    f"and a {WAIVER_CLEAR_DAYS}-day clear period (verified league settings). A "
    f"player dropped inside that window is ON WAIVERS, not a free agent — and "
    f"this cache dates only drops made in this league in the last two weeks "
    f"(the Notable free agents list)."
)


def eligibility(*, snapshot_as_of: str, unrostered_since: str = "") -> Eligibility:
    """Honest add-eligibility for an unrostered player.

    Takes no player id on purpose: there is nothing player-specific to look
    up. Every unrostered player is in exactly the same evidential position —
    absent from the snapshot, with an unknown waiver clock — and a signature
    that accepted an id would imply this function knows something about him
    that it does not.
    """
    basis = [f"on no roster in the league snapshot taken {snapshot_as_of}"]
    if unrostered_since:
        basis.append(f"also unrostered in the previous snapshot ({unrostered_since}), "
                     f"which is evidence of a settled free agent but not proof — he "
                     f"could have been added and dropped again in between")
    basis.append(WAIVER_RULE)
    return Eligibility(
        "UNVERIFIED",
        tuple(basis),
        "Open the player in Sleeper: it shows FREE AGENT or the waiver clear "
        "time. Claim there; this page never submits anything.")


@dataclass(frozen=True)
class WaiverBoard:
    upgrades: tuple[Upgrade, ...]        # lineup gains only, largest first
    pool_size: int
    evaluated: int
    unprojected: int
    droppable: tuple[Player, ...]        # ranked cheapest-to-lose first
    abstained: str = ""
    notes: tuple[str, ...] = field(default=())
    #: Roster players deliberately withheld from the drop ranking, with the
    #: reason. Never empty-by-accident: see `protected_players`.
    protected: tuple[tuple[Player, str], ...] = field(default=())
    #: Same-position research, lineup unchanged, future value unpriced.
    watchlist: tuple[Watch, ...] = field(default=())
    #: Positions the board could not compare like for like, with the reason.
    coverage: tuple[str, ...] = field(default=())
    #: The radar: every projected pool player with his verdict, LINEUP first
    #: (largest gain), then RESEARCH by gap, then the rest by projection.
    candidates: tuple[Candidate, ...] = field(default=())
    #: Pool coverage per position, so the page can say what was NOT looked at.
    positions: tuple[PositionCoverage, ...] = field(default=())
    #: The open-active-spot count the board used (unknown = None).
    capacity: "RosterCapacity | None" = None


#: How many watchlist rows per position. Research, so short.
WATCHLIST_PER_POSITION = 3
#: How many alternative drops an upgrade carries. Enough to show an
#: either/or and its fallback; bounded so the archive stays small.
ALTERNATIVE_DROPS = 3


#: Sleeper's documented rule for a started starter (support.sleeper.com,
#: "Why was someone able to drop their starter after they have played?",
#: read 2026-09-24): he leaves a roster only through a waiver claim that was
#: submitted before his kickoff, and even then stays locked in the lineup
#: with his points counting. A free-agent move cannot drop him.
STARTED_STARTER_RULE = (
    "a starter whose game has started stays in your lineup for the week; "
    "Sleeper only lets him go through a waiver claim submitted before his "
    "kickoff (support.sleeper.com), so he is not offered as a drop")


def drop_rule(p: Player) -> str:
    """"" when dropping `p` right now is known to be allowed; otherwise the
    exact check the owner has to make in Sleeper before relying on it.

    Sleeper documents the started-STARTER case (never a drop; see
    `protected_players`) and a commissioner lock on all moves, but not the
    started-BENCH case: nothing official says whether a bench player can be
    dropped once his game has kicked off. The league object's `bench_lock`
    field is not defined in Sleeper's API docs, so it is not relied on. An
    unknown rule is a check, never a permission.
    """
    if p.lineup == "START" and (p.locked or not p.lock_known):
        return STARTED_STARTER_RULE
    if p.locked:
        return (f"{p.name}'s game has started; Sleeper's documentation does not "
                f"say whether a bench player can be dropped after kickoff — open "
                f"{p.name} in Sleeper and see whether it offers a drop for him, "
                f"without submitting anything; never make a real drop to find out")
    if not p.lock_known:
        return (f"{p.name}'s kickoff could not be established, so whether his game "
                f"has started (and whether Sleeper still lets you drop a bench "
                f"player then) is unknown — open {p.name} in Sleeper and see "
                f"whether it offers a drop, without submitting anything")
    return ""


def protected_players(roster: Sequence[Player]) -> tuple[tuple[Player, str], ...]:
    """Roster players that must NOT be offered as an automatic drop, paired
    with the reason a human has to overrule.

    The categories, and why each is a protection rather than a low ranking:

      * **Withheld zero** — bye, Out, IR, suspended. The 0.0 on the page is a
        statement about THIS WEEK's availability, not about the player. He may
        be the best asset on the roster; sorting by projected points put him
        first in line to be cut. Pricing him needs rest-of-season value, which
        this repo does not model and will not fake (rule #5).
      * **In the IR slot** — same argument, plus dropping him surrenders a
        roster spot the league gave you for free.
      * **Unprojected** — "we could not project him" is not "he is worth
        nothing" (this one was already respected, and stays).
      * **Not provably movable** — a starter who is locked, or whose lock
        state is unknown, cannot be shown to be droppable right now.
    """
    out: list[tuple[Player, str]] = []
    for p in roster:
        if p.lineup == "START" and not p.movable:
            out.append((p, f"starting and not provably movable — {p.lock_reason}; "
                        + STARTED_STARTER_RULE))
        elif p.lineup == "IR":
            # Checked before the withheld branch: an IR player is almost always
            # withheld too, and "you would surrender the roster spot" is the
            # more actionable of the two true statements.
            out.append((p, "in the IR slot — dropping him gives up the roster spot "
                        "the league grants for an injured player, and his 0 this "
                        "week says nothing about the rest of the season"))
        elif not p.projected:
            out.append((p, "no projection: " + "; ".join(p.projection.reasons)
                        + " — unknown value is not zero value"))
        elif p.projection.is_withheld:
            model = p.projection.model_mean
            worth = (f"he projected {model:.2f} before the withholding"
                     if isinstance(model, (int, float)) else "his value is unmeasured")
            out.append((p, "projected 0 because he will not play this week ("
                        + "; ".join(p.projection.reasons) + f"), not because he is "
                        f"worth 0 — {worth}, and no rest-of-season model exists here "
                        f"to price the weeks after this one"))
    return tuple(out)


def droppable_players(roster: Sequence[Player]) -> tuple[Player, ...]:
    """Roster players this board may propose dropping, lowest projection first
    (`rank_drops` then orders them by what each adds to the lineup).

    "Cheapest" is only meaningful across players whose projections are
    comparable, so everything `protected_players` names is excluded first.
    What remains is ranked by this week's projected points, which is still a
    one-week view; the page says so.
    """
    held = {id(p) for p, _ in protected_players(roster)}
    cands = [p for p in roster if id(p) not in held]
    return tuple(sorted(cands, key=lambda p: (p.value or 0.0)))


#: Roster-position tags that are not ACTIVE roster spots. Sleeper keeps IR
#: and taxi spots in league settings, not in `roster_positions`; they are
#: excluded here too in case a league object lists them.
_NON_ACTIVE_SLOTS = frozenset({"IR", "TAXI", "RESERVE"})


@dataclass(frozen=True)
class RosterCapacity:
    """Open ACTIVE roster spots, or None when that cannot be established.

    Active spots are the league's `roster_positions` (starters + BN) minus
    any IR/taxi entries; active players are the roster's `players` minus its
    `reserve` (IR) and `taxi` lists. A raw player count is never the answer:
    an IR or taxi player does not use an active spot, and neither list is a
    free active spot."""
    open_spots: int | None
    active_spots: int | None = None
    active_players: int | None = None
    reason: str = ""

    @property
    def known(self) -> bool:
        return self.open_spots is not None

    def check(self) -> str:
        """The owner's check when the count is unknown ("" when known)."""
        if self.known:
            return ""
        return (f"whether your roster has an open active spot could not be "
                f"established ({self.reason}); open your roster in Sleeper — if it "
                f"shows an empty bench spot, this pickup needs no drop at all")


def roster_capacity(roster_positions: object, roster: object) -> RosterCapacity:
    if not isinstance(roster_positions, (list, tuple)) or not roster_positions:
        return RosterCapacity(None, reason="the league snapshot carries no roster_positions")
    if not isinstance(roster, Mapping) or not isinstance(roster.get("players"), list):
        return RosterCapacity(None, reason="the owner's roster lists no players")
    held: set[str] = set()
    for key in ("reserve", "taxi"):
        if key not in roster:
            return RosterCapacity(None, reason=f"the roster object has no `{key}` field, so "
                                               f"who is off the active roster is unknown")
        extra = roster.get(key)
        if extra is None:            # Sleeper sends null for an empty list
            continue
        if not isinstance(extra, list):
            return RosterCapacity(None, reason=f"the roster's `{key}` field is not a list")
        held |= {normalize_id(x) for x in extra}
    spots = sum(1 for s in roster_positions if str(s).upper() not in _NON_ACTIVE_SLOTS)
    active = len({normalize_id(x) for x in roster["players"]} - held)
    if active > spots:
        return RosterCapacity(None, spots, active,
                              f"{active} active players against {spots} active spots — "
                              f"the snapshot is inconsistent")
    return RosterCapacity(spots - active, spots, active,
                          f"{active} of {spots} active spots used (IR and taxi excluded)")


def _best_points(roster: Sequence[Player], starters: Sequence[str],
                 slots: Sequence[str]) -> tuple[float, tuple[Player | None, ...]]:
    plan = plan_lineup(roster, starters, slots, locks_known=True)
    return plan.best_points, plan.best


#: Positions streamed week to week: a second one covers for nobody, because a
#: replacement is always on the wire. Once a pickup takes his slot he is spare.
_STREAMED = frozenset({"K", "DEF", "DST"})


def rank_drops(drops: Sequence[Player], roster: Sequence[Player],
               starters: Sequence[str], slots: Sequence[str]) -> tuple[Player, ...]:
    """`drops`, cheapest to lose first, by what each adds to the lineup.

    Owner decision 2026-12-25 (#45 item 5): a bench player counts only for
    what he adds to this week's best legal lineup, so a third quarterback who
    cannot start is a cheaper drop than a running back with a lower
    projection. Every bench player adds 0 to the lineup as it stands, so ties
    are broken in this order:

    1. points lost from the best lineup if he goes;
    2. spare players first: a second kicker or defence (`_STREAMED`), or one
       who can fill no flex slot and has a better starter AND a better backup
       at his position, such as a third quarterback;
    3. the most points lost if he goes and any one starter is also out (a
       starter whose game has begun still counts, so an only backup stays
       worth something on a Sunday);
    4. his own projection.

    `roster` is the roster to judge on, so a pickup belongs in it: the starter
    he replaces then adds nothing."""
    def best(gone: frozenset[str]) -> float:
        return _best_points([p for p in roster if p.sleeper_id not in gone],
                            ["0" if str(s) in gone else s for s in starters], slots)[0]

    points, lineup = _best_points(roster, starters, slots)
    without = {b.sleeper_id: best(frozenset({b.sleeper_id}))
               for b in lineup if b is not None}
    positions = {p.position for p in roster}

    def spare(p: Player) -> bool:
        own = [s for s in slots if eligible(s, p.position)]
        if any(eligible(s, o) for s in own for o in positions - {p.position}):
            return False                                   # he can fill a flex slot
        better = [o for o in roster if o.position == p.position and o is not p
                  and o.lineup != "IR" and (o.value or 0.0) >= (p.value or 0.0)
                  and (o.value or 0.0) > 0]
        return len(better) > len(own)

    def cost(p: Player) -> tuple[float, bool, float, float]:
        now = round(points - best(frozenset({p.sleeper_id})), 3)
        if p.position in _STREAMED:
            return now, False, 0.0, p.value or 0.0
        cover = max((round(base - best(frozenset({sid, p.sleeper_id})), 3)
                     for sid, base in without.items() if sid != p.sleeper_id), default=0.0)
        return now, not spare(p), cover, p.value or 0.0

    return tuple(sorted(drops, key=cost))


def build_board(roster: Sequence[Player], pool: Sequence[Player],
                starters: Sequence[str], slots: Sequence[str], *,
                locks_known: bool,
                capacity: RosterCapacity = RosterCapacity(0)) -> WaiverBoard:
    """Evaluate pickups against this week's best legal lineup.

    With a VERIFIED open active roster spot a pickup is evaluated as an add
    with no drop (same lineup, lock and gain > 0 rules); nobody is given up
    who does not have to be. With a full roster every gain needs a drop. With
    the count UNKNOWN the drop is still named — the cost can only be lower —
    and every such move carries the capacity check. The default (0 open) is
    the full-roster reading older callers relied on."""
    open_add = capacity.known and (capacity.open_spots or 0) > 0
    cap_check = capacity.check()
    pool_size = len(pool)
    # `movable`, not `not locked`: a free agent whose team's kickoff cannot be
    # established is not shown entering a lineup this week.
    projected = [p for p in pool if p.projected and p.movable]
    unprojected = pool_size - len([p for p in pool if p.projected])
    protected = protected_players(roster)
    # The radar lists every projected player, so the ones that cannot enter
    # this week's lineup are written down with the reason rather than dropped.
    immovable: list[Candidate] = []
    for p in pool:
        if not p.projected or p.movable:
            continue
        if p.locked:
            immovable.append(Candidate(p, LOCKED, "his game this week has kicked off "
                                       f"({p.lock_note}); he cannot enter this week's lineup"))
        else:
            immovable.append(Candidate(p, UNKNOWN, "lock state UNKNOWN — "
                                       f"{p.lock_note or 'his kickoff could not be established'}"
                                       "; no move involving him can be shown legal"))
    if not locks_known:
        why = ("lock state UNKNOWN — no schedule for this week, so whether a "
               "pickup could legally enter the lineup cannot be verified")
        cands = tuple(Candidate(p, UNKNOWN, why) for p in sorted(
            (p for p in pool if p.projected), key=lambda p: -(p.value or 0.0)))
        return WaiverBoard((), pool_size, 0, unprojected, (), abstained=why,
                           protected=protected, candidates=cands,
                           positions=_position_coverage(pool, cands))
    drops = droppable_players(roster)
    if not drops and not open_add:
        why = (f"no droppable player on the roster — all {len(protected)} candidate "
               f"drop(s) are protected (locked, unprojected, or projected 0 only "
               f"because they are not playing this week)"
               + (f"; {cap_check}" if cap_check else ""))
        cands = tuple(Candidate(p, COVERAGE, why + "; nothing to compare him against")
                      for p in sorted(projected, key=lambda p: -(p.value or 0.0)))
        cands = _sort_candidates(cands + tuple(immovable))
        return WaiverBoard((), pool_size, 0, unprojected, (), abstained=why,
                           protected=protected, candidates=cands,
                           positions=_position_coverage(pool, cands))

    base_points, base_best = _best_points(roster, starters, slots)
    base_ids = [b.sleeper_id for b in base_best if b is not None]
    # Like-for-like research compares same-position projections, so that
    # comparator stays the lowest projection; only the DROP is ranked by what
    # the player adds to the lineup.
    by_projection = drops
    drops = rank_drops(drops, roster, starters, slots)

    # Top candidates per position by projection; the rest are counted, and
    # listed on the radar as UNRANKED so the cap is visible rather than silent.
    by_pos: dict[str, list[Player]] = {}
    unranked: list[Candidate] = []
    for p in sorted(projected, key=lambda p: (p.value or 0.0), reverse=True):
        by_pos.setdefault(p.position, [])
        if len(by_pos[p.position]) < CANDIDATES_PER_POSITION:
            by_pos[p.position].append(p)
        else:
            unranked.append(Candidate(
                p, UNRANKED, f"projects below the top {CANDIDATES_PER_POSITION} available "
                f"{p.position}s this week, so he was not compared against the lineup"))
    candidates = [p for ps in by_pos.values() for p in ps]

    upgrades: list[Upgrade] = []
    watchlist: list[Watch] = []
    radar: list[Candidate] = []
    roster_ids = {p.sleeper_id for p in roster}
    cheapest_at: dict[str, Player] = {}
    for d in by_projection:
        cheapest_at.setdefault(d.position, d)
    watched: dict[str, int] = {}
    for add in candidates:
        if add.sleeper_id in roster_ids:
            continue
        if open_add:
            trial = list(roster) + [Player(add.sleeper_id, add.name, add.position, add.team,
                                           add.projection, "BENCH", add.locked, add.lock_note,
                                           add.availability, add.flags, add.gsis_id)]
            pts, best = _best_points(trial, starters, slots)
            gain = round(pts - base_points, 3)
            slot, displaced = "", None
            trial_ids = {b.sleeper_id for b in best if b is not None}
            for i, b in enumerate(best):
                if b is not None and b.sleeper_id == add.sleeper_id:
                    slot = slots[i]
                    break
            if slot:
                gone = [sid for sid in base_ids if sid not in trial_ids]
                displaced = next((p for p in roster if p.sleeper_id in gone), None)
            if gain > 0:
                u = Upgrade(add, None, gain, round(float(add.value or 0.0), 3), slot, displaced)
                upgrades.append(u)
                who = f", displacing {displaced.name}" if displaced is not None else ""
                radar.append(Candidate(
                    add, LINEUP, f"enters {slot}{who} for {gain:+.2f} to this week's best "
                    f"legal lineup, with NO drop: the roster has an open active spot "
                    f"({capacity.reason})", gain, None, slot, displaced, (),
                    cheapest_at.get(add.position), None))
                continue
        best_pair: Upgrade | None = None
        best_rank: tuple = ()
        tied: list[Upgrade] = []
        feasible: list[tuple[Player, float]] = []
        for drop in drops:
            trial = [p for p in roster if p.sleeper_id != drop.sleeper_id] + [
                Player(add.sleeper_id, add.name, add.position, add.team,
                       add.projection, "BENCH", add.locked, add.lock_note,
                       add.availability, add.flags, add.gsis_id)]
            trial_starters = [s if str(s) != drop.sleeper_id else "0" for s in starters]
            pts, best = _best_points(trial, trial_starters, slots)
            gain = round(pts - base_points, 3)
            slot, displaced = "", None
            trial_ids = {b.sleeper_id for b in best if b is not None}
            for i, b in enumerate(best):
                if b is not None and b.sleeper_id == add.sleeper_id:
                    slot = slots[i]
                    break
            if slot:
                gone = [sid for sid in base_ids if sid not in trial_ids]
                displaced = next((p for p in roster if p.sleeper_id in gone), None)
            depth = round(float(add.value or 0.0) - float(drop.value or 0.0), 3)
            cand = Upgrade(add, drop, gain, depth, slot, displaced)
            if gain > 0:
                feasible.append((drop, gain))
            # The best pair is the largest LINEUP gain among drops KNOWN to be
            # allowed now; the cheapest drop (`rank_drops` order)
            # breaks a tie. A drop whose legality is unverified (a bench
            # player whose game has started) is chosen only when no verified
            # drop improves the lineup at all, and then the move carries the
            # check. The raw point difference between the two players never
            # ranks.
            rank = (cand.lineup_gain > 0, not drop_rule(drop), cand.lineup_gain)
            if best_pair is None or rank > best_rank:
                best_pair, best_rank, tied = cand, rank, [cand]
            elif rank == best_rank:
                tied.append(cand)
        if best_pair is not None and best_pair.lineup_gain > 0 and len(tied) > 1:
            # Judged with the pickup on the roster, so the starter he replaces
            # counts as spare.
            joined = list(roster) + [
                Player(add.sleeper_id, add.name, add.position, add.team,
                       add.projection, "BENCH", add.locked, add.lock_note,
                       add.availability, add.flags, add.gsis_id)]
            cheapest = rank_drops([c.drop for c in tied], joined, starters, slots)[0]
            best_pair = next(c for c in tied if c.drop is cheapest)
        if best_pair is not None and best_pair.lineup_gain > 0:
            # Verified fallbacks first, then unverified ones, each by gain:
            # the "next feasible drop" a card names must be one that can be
            # made, counted for THIS move on its own.
            others = tuple((d, g) for d, g in sorted(
                feasible, key=lambda t: (bool(drop_rule(t[0])), -t[1]))
                if d.sleeper_id != best_pair.drop.sleeper_id)[:ALTERNATIVE_DROPS]
            check = drop_rule(best_pair.drop)
            u = Upgrade(best_pair.add, best_pair.drop, best_pair.lineup_gain,
                        best_pair.depth_gain, best_pair.slot, best_pair.displaces, others,
                        drop_check=check, capacity_check=cap_check)
            upgrades.append(u)
            who = (f", displacing {u.displaces.name}" if u.displaces is not None
                   and u.displaces.sleeper_id != u.drop.sleeper_id else "")
            radar.append(Candidate(
                add, LINEUP, f"enters {u.slot}{who} for {u.lineup_gain:+.2f} to this week's "
                f"best legal lineup, at the cost of dropping {u.drop.name} "
                f"({u.drop.position}, {u.drop.value or 0.0:.2f})",
                u.lineup_gain, u.drop, u.slot, u.displaces, others,
                cheapest_at.get(add.position), None, drop_check=check,
                capacity_check=cap_check))
            continue
        # Lineup unchanged. A like-for-like comparison only: the cheapest
        # droppable player at the SAME position, or nothing.
        versus = cheapest_at.get(add.position)
        if versus is None:
            radar.append(Candidate(
                add, COVERAGE, f"would not change this week's lineup, and the roster has "
                f"no droppable {add.position} to compare him against; whether a backup "
                f"{add.position} is worth a roster spot is not priced here"))
            continue
        gap = round(float(add.value or 0.0) - float(versus.value or 0.0), 3)
        if gap > 0 and watched.get(add.position, 0) < WATCHLIST_PER_POSITION:
            watched[add.position] = watched.get(add.position, 0) + 1
            watchlist.append(Watch(add, versus, gap))
        if gap > 0:
            radar.append(Candidate(
                add, RESEARCH, f"would not change this week's lineup; projects {gap:+.2f} "
                f"above your cheapest droppable {add.position}, {versus.name} "
                f"({versus.value or 0.0:.2f}). Research only: his value after this "
                f"week is not priced here", versus=versus, gap=gap))
        else:
            radar.append(Candidate(
                add, BELOW, f"would not change this week's lineup and projects "
                f"{gap:+.2f} against your cheapest droppable {add.position}, "
                f"{versus.name} ({versus.value or 0.0:.2f}); no reason to move",
                versus=versus, gap=gap))
    upgrades.sort(key=lambda u: (u.lineup_gain,
                                 -((u.drop.value or 0.0) if u.drop is not None else 0.0)),
                  reverse=True)
    all_cands = _sort_candidates(tuple(radar) + tuple(unranked) + tuple(immovable))
    coverage: list[str] = []
    for pos in sorted({p.position for p in candidates}):
        if pos in cheapest_at:
            continue
        held = [p for p in roster if p.position == pos]
        why = ("no player at that position on the roster" if not held else
               "every roster player at that position is protected from the drop "
               "list (" + "; ".join(f"{p.name}: {r.split(' — ')[0]}"
                                     for p, r in protected if p.position == pos) + ")")
        coverage.append(f"{pos}: no like-for-like comparison — {why}. An available "
                        f"{pos} is not ranked against a player at another position, and "
                        f"whether a backup {pos} is worth a roster spot is not priced here")
    notes = (
        "FAAB price not modelled (QUANT_FOUNDATIONS §7 is unverified); "
        "rest-of-season value not modelled — every gain here is THIS WEEK's "
        "best legal lineup, and a pickup that leaves this week's lineup unchanged "
        "is research, not an upgrade",
        WAIVER_RULE,
        f"{len(protected)} roster player(s) are protected from the drop list "
        f"and named with the reason; a player who scores 0 this week because "
        f"he is not playing is not a player worth 0",
    )
    if open_add:
        notes += (f"Roster capacity: {capacity.reason}, so a pickup that improves this "
                  f"week's lineup is an add with NO drop",)
    elif cap_check:
        notes += ("Roster capacity UNKNOWN: " + cap_check,)
    return WaiverBoard(tuple(upgrades), pool_size, len(candidates), unprojected,
                       drops, notes=notes, protected=protected,
                       watchlist=tuple(watchlist), coverage=tuple(coverage),
                       candidates=all_cands, positions=_position_coverage(pool, all_cands),
                       capacity=capacity)


_VERDICT_RANK = {v: i for i, v in enumerate(VERDICTS)}


def _sort_candidates(cands: Sequence[Candidate]) -> tuple[Candidate, ...]:
    """LINEUP by gain, RESEARCH by gap, then everything else by projection;
    the verdict order is the reading order of the page."""
    return tuple(sorted(cands, key=lambda c: (
        _VERDICT_RANK.get(c.verdict, 9), -(c.lineup_gain or 0.0), -(c.gap or 0.0),
        -(c.add.value or 0.0), c.add.name)))


def _position_coverage(pool: Sequence[Player], cands: Sequence[Candidate]
                       ) -> tuple[PositionCoverage, ...]:
    out = []
    by_id = {c.add.sleeper_id: c for c in cands}
    for pos in sorted({p.position for p in pool}):
        here = [p for p in pool if p.position == pos]
        verdicts = [by_id[p.sleeper_id].verdict for p in here if p.sleeper_id in by_id]
        projected = [p for p in here if p.projected]
        out.append(PositionCoverage(
            pos, len(here), len(projected),
            sum(1 for v in verdicts if v in (LINEUP, RESEARCH, COVERAGE, BELOW)),
            len(here) - len(projected),
            sum(1 for v in verdicts if v == LOCKED),
            sum(1 for v in verdicts if v == UNKNOWN)))
    return tuple(out)


def pool_players(ids: Iterable[str], players: Mapping[str, Mapping[str, object]],
                 crosswalk: Crosswalk, projector, lock) -> list[Player]:
    """Turn available ids into optimizer Players. `projector(sid, gsis, pos,
    team)` returns a Projection; `lock(team)` returns a `gridiron.lineup.Lock`
    whose three-valued state decides whether the pickup can be shown entering
    a lineup at all."""
    out: list[Player] = []
    for sid in ids:
        rec = players.get(sid) or {}
        pos = str(rec.get("position") or "").upper()
        team = str(rec.get("team") or (sid if is_dst_id(sid) else ""))
        gid = crosswalk.gsis(sid) or ""
        proj: Projection = projector(sid, gid, pos, team)
        lk = lock(team)
        if is_dst_id(sid):
            pos = "DEF"
        name = str(rec.get("full_name") or "") or (f"{team or sid} DST" if is_dst_id(sid)
                                                    else f"sleeper:{sid}")
        out.append(Player(sid, name, pos,
                          team, proj, "FA", lk.locked, lk.note, "", (), gid,
                          lk.known, lk.kickoff))
    return out
