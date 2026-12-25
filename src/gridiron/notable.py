"""Free agents the page must not leave unnamed.

The Free Agent Radar ranks every pool player it can PROJECT. Everyone else
was a count ("missing evidence: 346"), and that is how a former starter sat
in the pool for five days, unranked, until another manager claimed him
(2026 week 7: dropped by a league team on a Thursday night, on the exempt
list, no game yet this season, Sleeper projecting him from the Tuesday on).

Two lists close that hole (`build_watch`). Neither is a projection of ours
and neither is a move: they say WHO to look at, and why, with the check the
owner makes in Sleeper.

  * notable — a pool player who was a starter last season (`prior_lines`:
    league points per game, ranked within his position LAST season among
    players with `MIN_PRIOR_GAMES`), or who was dropped by a team in THIS
    league in the last `DROP_WINDOW_DAYS` days (`league_drops`, from the
    snapshot's transactions) and is worth a look this week: Sleeper ranks
    him a starter at his position, or ours or Sleeper's number reaches the
    owner's weakest eligible starter (an empty slot he can fill counts as
    0). A player designated Out is never "worth a look this week".
    Each row carries the drop and the waiver clock the league's settings
    imply (`waiver_clock`), his status tags and both numbers.
  * market — every pool player WE abstain on, and who is not known to sit
    (withheld, or designated Out by Sleeper), for whom Sleeper's pre-kickoff
    projection exists, sorted by it, with OUR reason for abstaining and
    what Sleeper's number would mean against the owner's weakest eligible
    starter. Labelled as Sleeper's number, never ours.

The first-screen ALERT is a transition (rule #8), `ALERT_HOURS` each, and
almost all of it is read off THIS build's data, not compared with an
earlier record: each change of a league drop's waiver clock (`waiver_clock`:
dropped; his waiver period ran out and he became an instant add; his game
locked him on waivers until the weekly run, when claims are the only way
in; the run freed him again), from the league's transactions and the real
kickoffs. The one carried comparison is a pool entry (an NFL activation, a
Sleeper status change, a dropped player who only now has a team; never a
team defense, which leaves and re-enters the pool with the model's DEF
inputs), against a recent, non-degraded previous record (`PreviousWatch`),
and only when this build can see the league's drops. Never the owner's own
drop. A starter from last
season who has sat in the pool for weeks stays in the radar's list and off
the first screen.

Joins are by id only (rule #3): Sleeper ids from the snapshot and the pool,
gsis ids through the crosswalk the pool was built with; last season's box
scores are keyed by nflverse `player_id` (gsis).
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd

from gridiron.designations import unread
from gridiron.ids import normalize_id, nflverse_team
from gridiron.league_config import (DEFAULT_SCORING, WAIVER_CLEAR_DAYS,
                                    WAIVER_CLEAR_WEEKDAY, ScoringRules)
from gridiron.lineup import Player, eligible
# A feed with fewer players than this at a position is a failed fetch, not a
# ranking (the floor `feed_absence` uses).
from gridiron.models.advanced import FEED_MIN_PER_POSITION
from gridiron.openings import (KIND_QUESTIONABLE, RISK_POSITIONS, SLEEPER_QUESTIONABLE,
                               RoleRisk, find_vacancies, handcuffs, lines_by_player,
                               opening_reasons, role_risks, volume_reason, workload_collapses)
from gridiron.usage import score_frame

#: A "starter last season" by league points per game, within position.
STARTER_RANK = {"QB": 12, "RB": 24, "WR": 30, "TE": 12}
MIN_PRIOR_GAMES = 4
#: How far back a league drop still makes a pool player notable.
DROP_WINDOW_DAYS = 10
#: A league drop is worth a look when, in one of his team's last
#: `DROP_ROLE_WEEKS` weeks, he had a real role: at least this many
#: opportunities (targets + carries) OR this share of snaps. 2026-12-03:
#: a back dropped after a 13-opportunity, 32%-snap game was claimable for two
#: days and nothing said so (he was neither last season's starter nor this
#: week's). Volume only (rule #6). Owner decision pending.
DROP_ROLE_WEEKS = 2
DROP_ROLE_OPPS = {"RB": 10.0, "WR": 5.0, "TE": 4.0}
DROP_ROLE_SNAP_PCT = {"RB": 30.0, "WR": 60.0, "TE": 50.0}
#: A notable row is on the first screen this long after each transition.
ALERT_HOURS = 48
#: Rows shown before "and N more" (the record keeps every notable row: its
#: first-seen times carry to the next build).
NOTABLE_CAP = 12
MARKET_CAP = 15
#: Rows of the role-and-volume list shown before "and N more".
WORK_CAP = 12
#: Sleeper runs this league's waivers at about 03:15 Eastern on the waiver
#: day (every claim in the league's history processed 07:15-07:17 UTC on a
#: Wednesday); 03:20 keeps a build in between from calling it done.
WAIVER_RUN_LOCAL_HOUR = 3
WAIVER_RUN_LOCAL_MINUTE = 20
#: A previous record older than this compares nothing (the board builds
#: every few hours; a gap this long is an outage, and entries during it are
#: unknown, not new).
PREVIOUS_MAX_GAP = timedelta(hours=24)
_ET = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class PriorLine:
    """One player's last regular season, scored with this league's rules."""

    gsis_id: str
    position: str             # LAST season's (nflverse): an FB there is not an RB
    team: str
    games: int
    ppg: float
    rank: int | None          # within that position, among MIN_PRIOR_GAMES players

    @property
    def starter(self) -> bool:
        cutoff = STARTER_RANK.get(self.position)
        return bool(cutoff and self.rank is not None and self.rank <= cutoff)

    def describe(self, season: int | None = None) -> str:
        yr = f"{season} " if season else "last season "
        rk = f"{self.position}{self.rank}, " if self.rank else ""
        return f"{yr}{rk}{self.ppg:.1f} ppg over {self.games} g"


def prior_lines(prior_weekly: pd.DataFrame | None,
                rules: ScoringRules = DEFAULT_SCORING) -> dict[str, PriorLine]:
    """gsis id -> last season's line, scored by `gridiron.scoring` (rule #2).
    Empty when the frame is absent: an unknown prior season is unknown."""
    if prior_weekly is None or len(prior_weekly) == 0 or "player_id" not in prior_weekly \
            or "position" not in prior_weekly or "week" not in prior_weekly:
        return {}
    f = score_frame(prior_weekly, rules)
    f["gsis_id"] = f["player_id"].map(normalize_id)
    f = f.loc[f["gsis_id"] != ""]
    team_col = next((c for c in ("team", "recent_team") if c in f), None)
    f["_team"] = f[team_col].fillna("").astype(str) if team_col else ""
    f["position"] = f["position"].fillna("").astype(str)
    g = f.sort_values("week").groupby("gsis_id")
    summ = pd.DataFrame({"position": g["position"].last(), "team": g["_team"].last(),
                         "games": g["week"].nunique(), "ppg": g["league_points"].mean()})
    summ["rank"] = None
    ok = summ["games"] >= MIN_PRIOR_GAMES
    summ.loc[ok, "rank"] = (summ.loc[ok].groupby("position")["ppg"]
                            .rank(ascending=False, method="first"))
    out = {}
    for gid, r in summ.iterrows():
        rank = None if r["rank"] is None or pd.isna(r["rank"]) else int(r["rank"])
        out[str(gid)] = PriorLine(str(gid), str(r["position"] or ""), str(r["team"] or ""),
                                  int(r["games"]), float(r["ppg"]), rank)
    return out


@dataclass(frozen=True)
class Drop:
    """The latest completed drop of one player by a team in this league."""

    sleeper_id: str
    roster_id: int | None
    at: datetime
    kind: str                 # free_agent | waiver | trade | commissioner

    def describe(self, mine: int | None = None) -> str:
        who = (f"YOU (roster #{self.roster_id})" if mine is not None and self.roster_id == mine
               else f"roster #{self.roster_id}" if self.roster_id is not None
               else "a league team")
        return f"dropped by {who} {self.at:%a %d %b %H:%M} UTC"


def league_drops(transactions: Mapping[str, object] | None) -> tuple[dict[str, Drop], str]:
    """sleeper id -> latest completed drop, from the snapshot's
    `transactions` block (`SleeperReadOnly.recent_transactions`), and a
    sentence when the block is missing or failed (drops UNKNOWN, not none)."""
    if not isinstance(transactions, Mapping):
        return {}, "league transactions not in this snapshot: drops UNKNOWN"
    if transactions.get("error"):
        return {}, f"league transactions not read ({transactions.get('error')}): drops UNKNOWN"
    out: dict[str, Drop] = {}
    for t in transactions.get("rows") or []:
        if not isinstance(t, Mapping) or t.get("status") != "complete" \
                or not isinstance(t.get("drops") or {}, Mapping):
            continue
        stamp = t.get("status_updated") or t.get("created")
        try:
            at = datetime.fromtimestamp(float(stamp) / 1000.0, tz=timezone.utc)
        except (TypeError, ValueError, OverflowError):
            continue
        for sid, rid in (t.get("drops") or {}).items():
            sid = normalize_id(sid)
            prev = out.get(sid)
            if sid and (prev is None or at > prev.at):
                try:
                    roster = int(rid)
                except (TypeError, ValueError):
                    roster = None
                out[sid] = Drop(sid, roster, at, str(t.get("type") or ""))
    return out, ""


def _runs_around(t: datetime) -> list[datetime]:
    local = t.astimezone(_ET)
    out = []
    for i in range(-8, 9):
        d = local.date() + timedelta(days=i)
        if d.weekday() == WAIVER_CLEAR_WEEKDAY:
            out.append(datetime(d.year, d.month, d.day, WAIVER_RUN_LOCAL_HOUR,
                                WAIVER_RUN_LOCAL_MINUTE, tzinfo=_ET).astimezone(timezone.utc))
    return out


def next_waiver_run(after: datetime) -> datetime:
    """The first league waiver run strictly after `after`: the waiver day
    (WAIVER_CLEAR_WEEKDAY, Monday = 0) at about 03:20 Eastern."""
    return min(r for r in _runs_around(after) if r > after)


def last_waiver_run(at: datetime) -> datetime:
    """The latest league waiver run at or before `at`."""
    return max(r for r in _runs_around(at) if r <= at)


def waiver_run_after(dropped: datetime) -> datetime:
    """The end of a drop's episode: the first waiver run after his
    `WAIVER_CLEAR_DAYS`-day clear. By then he has been claimed, or he was a
    free agent until his kickoff and is one again after the run."""
    return next_waiver_run(dropped + timedelta(days=WAIVER_CLEAR_DAYS) - timedelta(seconds=1))


@dataclass(frozen=True)
class WaiverClock:
    """Where a dropped player stands, by the league's settings and its own
    transaction history (Sleeper keeps the authoritative clock on his player
    card).

    The cycle, consistent with every drop and add in this league's 2026
    history: on WAIVERS for `WAIVER_CLEAR_DAYS` after the drop; then a FREE
    AGENT (an instant add) until his game kicks off — or the week's LAST
    game does (a bye, no NFL team: no free-agent add was ever made between a
    week's last kickoff and the run, and such players were taken by
    Tuesday waiver claims); then LOCKED on waivers until the weekly run;
    then free again."""

    phase: str                    # WAIVERS | FREE_AGENT | LOCKED | UNSURE
    since: datetime               # when this phase began
    until: datetime | None
    text: str
    #: Every change so far (dropped, became a free agent, locked until the
    #: run, freed by the run): each changes what the owner can do, so each is
    #: a transition the first screen shows for ALERT_HOURS (rule #8).
    events: tuple[datetime, ...] = ()


def _t(t: datetime) -> str:
    return f"{t:%a %d %b %H:%M} UTC"


def waiver_clock(drop: Drop, now: datetime, *, kickoffs: Iterable[datetime | None] = (),
                 slate_ends: Iterable[datetime | None] = (),
                 open_weeks: Iterable[datetime | None] = (),
                 game_time_unknown: bool = False) -> WaiverClock:
    """The phase `drop`'s player is in at `now`. `kickoffs` are his own
    known games (last week's, this week's, next week's); `slate_ends` the
    last kickoff of each of those weeks where it is KNOWN (from it, every
    unrostered player is on waivers until the run); `open_weeks` the first
    known kickoff of each week whose last kickoff is not known (None: a week
    the schedule cannot place at all); `game_time_unknown` says his own game
    this week has no time. A "free" conclusion inside a cycle the unknowns
    touch reads UNSURE. Neutral wording: a clock, never an instruction
    (rule #11)."""
    own = sorted(k for k in kickoffs if k is not None)
    ends = sorted(e for e in slate_ends if e is not None)
    opens = list(open_weeks)
    known = own + ends
    clear = drop.at + timedelta(days=WAIVER_CLEAR_DAYS)
    prev_run, run = last_waiver_run(now), next_waiver_run(now)
    tail = " (the league's settings and its history; his Sleeper card is the authority)"

    def lock_in(start: datetime, end: datetime) -> datetime | None:
        cands = [k for k in known if start <= k < end]
        return min(cands) if cands else None

    def unsure_in(start: datetime, end: datetime) -> bool:
        return game_time_unknown or any(f is None or start <= f < end for f in opens)

    lock = lock_in(prev_run, run)        # when this cycle locks him (None: no lock known)
    if now < clear:
        # a lock inside his clear's own cycle keeps him on waivers to that
        # cycle's run (the clear may cross a run: a Tuesday-night drop and a
        # Thursday game)
        cycle = last_waiver_run(clear)
        at_clear = lock_in(cycle, clear + timedelta(seconds=1))
        free_at = next_waiver_run(clear) if at_clear is not None else clear
        hedge = at_clear is None and unsure_in(cycle, clear + timedelta(seconds=1))
        return WaiverClock("WAIVERS", drop.at, free_at,
                           f"on waivers since the drop: claims only, until about "
                           f"{_t(free_at)}"
                           + (" (a game time is missing here, so it may run to the weekly "
                              "run)" if hedge else "") + tail, (drop.at,))
    # every unrostered player is locked from the week's last kickoff to each
    # run, so a player unrostered at the last run, in a cycle with a game
    # (week 1's first run has none), was freed by it
    before = last_waiver_run(prev_run - timedelta(seconds=1))
    locked_then = lock_in(before, prev_run) is not None
    free_from = max(clear, prev_run) if drop.at < prev_run and locked_then else clear
    if lock is not None and lock <= now and lock >= free_from:
        return WaiverClock("LOCKED", lock, run,
                           f"on waivers since {_t(lock)} (his game or the week's last game "
                           f"kicked off) until the weekly run, about {_t(run)}: claims only"
                           + tail, (drop.at, free_from, lock))
    if lock is not None and lock <= now:  # locked before he was free: waivers to the run
        return WaiverClock("LOCKED", free_from, run,
                           f"on waivers until the weekly run, about {_t(run)}: claims only"
                           + tail, (drop.at,))
    # the next lock, in this cycle or a later one (nothing happens at a run
    # that no game reached: before the season's first games)
    later = [k for k in known if k > now]
    upcoming = min(later) if later else None
    if upcoming is None or unsure_in(prev_run, upcoming):
        return WaiverClock("UNSURE", free_from, upcoming,
                           f"a free agent since about {_t(free_from)} until his game, or the "
                           f"week's last game, kicks off (a time is missing here)"
                           + (f"; on waivers from {_t(upcoming)} at the latest" if upcoming
                              else "; then on waivers until the weekly run") + tail,
                           (drop.at, free_from))
    return WaiverClock("FREE_AGENT", free_from, upcoming,
                       f"a FREE AGENT (an instant add) since about {_t(free_from)}, until "
                       f"{_t(upcoming)} (his game or the week's last game kicks off)" + tail,
                       (drop.at, free_from))


def pool_clock(sleeper_id: str, now: datetime, drop: Drop | None = None,
               **clock: object) -> WaiverClock:
    """`waiver_clock` for a pool player, dropped or not. With no league drop
    on record he has been unrostered since before the last run, so the
    league's weekly cycle alone places him (free from the run until his game,
    or the week's last game, locks him); the stand-in drop is never shown."""
    if drop is None:
        drop = Drop(normalize_id(sleeper_id), None,
                    last_waiver_run(now) - timedelta(days=WAIVER_CLEAR_DAYS + 7), "none")
    return waiver_clock(drop, now, **clock)  # type: ignore[arg-type]


@dataclass(frozen=True)
class RiskRow:
    """An RB starter's role at risk this week (`gridiron.openings.role_risks`)
    and where his backup is: in the pool (`holder` "pool", with the board's
    waiver clock), on the owner's roster ("yours"), on another team's
    ("other"), or nowhere the league snapshot shows ("unknown"). A watch row:
    never a move, never a projection, never a claim."""

    risk: RoleRisk
    holder: str
    waiver: str
    clock: WaiverClock | None = None
    first_seen: datetime | None = None
    alert: bool = False

    @property
    def key(self) -> str:
        return self.risk.key

    def record(self) -> dict:
        r = self.risk

        def back(b):
            return None if b is None else {"id": b.sleeper_id, "gsis_id": b.gsis_id,
                                           "name": b.name, "snap_pct": b.snap_pct}
        return {"key": self.key, "week": r.week, "team": r.team, "position": r.position,
                "starter": back(r.starter), "starter_opps": round(r.starter_opps, 1),
                "kind": r.kind, "signal": r.signal, "backup": back(r.backup),
                "runner_up": back(r.runner_up),
                "committee": r.committee, "unknown_snaps": list(r.unknown_snaps),
                "holder": self.holder, "waiver": self.waiver,
                "waiver_phase": None if self.clock is None else self.clock.phase,
                "alert": self.alert, "first_seen": _iso(self.first_seen)}


def drop_role_reason(position: str, lines, through_week: int | None) -> str:
    """Why a dropped player had a real role lately (his best recent game by
    opportunities), or "" when he did not, or when it is unknown."""
    pos = str(position or "").upper()
    if pos not in DROP_ROLE_OPPS or through_week is None:
        return ""
    recent = [ln for ln in lines if ln.week > int(through_week) - DROP_ROLE_WEEKS]
    hits = [ln for ln in recent
            if (ln.opps is not None and ln.opps >= DROP_ROLE_OPPS[pos])
            or (ln.snap_pct is not None and ln.snap_pct >= DROP_ROLE_SNAP_PCT[pos])]
    if not hits:
        return ""
    ln = max(hits, key=lambda x: (x.opps or 0.0, x.week))
    bits = []
    if ln.opps is not None:
        bits.append(f"{ln.opps:.0f} opportunities")
    if ln.snap_pct is not None:
        bits.append(f"{ln.snap_pct:.0f}% of snaps")
    return f"a real role in week {ln.week}: " + ", ".join(bits) + " (volume only, rule #6)"


def market_ranks(players: Mapping[str, object] | None) -> dict[str, int]:
    """sleeper id -> rank of his Sleeper projection within his position, over
    the whole feed (`gridiron.shadow.read_shadow` players). A position the
    feed lists fewer than `FEED_MIN_PER_POSITION` players at is not ranked."""
    by_pos: dict[str, list[tuple[float, str]]] = {}
    for sid, v in (players or {}).items():
        if isinstance(v, Mapping) and v.get("points") is not None and v.get("position"):
            by_pos.setdefault(str(v["position"]), []).append((float(v["points"]),
                                                              normalize_id(sid)))
    out: dict[str, int] = {}
    for rows in by_pos.values():
        if len(rows) < FEED_MIN_PER_POSITION:
            continue
        for i, (_, sid) in enumerate(sorted(rows, key=lambda r: (-r[0], r[1])), 1):
            out[sid] = i
    return out


@dataclass(frozen=True)
class Starter:
    name: str
    mean: float
    empty: bool = False         # an empty slot: anything above 0 fills it

    def reached_by(self, value: float) -> bool:
        return value > self.mean if self.empty else value >= self.mean


def weakest_starter(best: Sequence[Player | None], slots: Sequence[str], position: str,
                    roster: Sequence[Player] = ()) -> Starter | None:
    """The owner's lowest-projected starter in a slot `position` can fill
    (its own slot, or FLEX for RB/WR/TE), from the best legal lineup. A slot
    the lineup leaves EMPTY counts as 0 when no active roster player could
    fill it (an unprojected or frozen player there is unknown, not empty; one
    whose game has kicked off can never move in, so it does not count)."""
    placed = {p.sleeper_id for p in best if p is not None}
    out: list[Starter] = []
    for s, p in zip(slots, best):
        if not eligible(s, position):
            continue
        if p is not None and p.projection.usable:
            out.append(Starter(p.name, float(p.projection.mean)))
        elif p is None and roster and not any(
                r.lineup != "IR" and r.sleeper_id not in placed and eligible(s, r.position)
                and not (r.lock_known and r.locked) for r in roster):
            out.append(Starter(f"an empty {s} slot", 0.0, empty=True))
    return min(out, key=lambda x: x.mean) if out else None


def _status(p: Player, sleeper: Mapping[str, object], reserve: set[str] | None,
            reserve_week: int | None) -> str:
    bits = []
    tag = str(sleeper.get("injury_status") or "")
    if tag:
        bits.append(f"Sleeper: {tag}")
    if unread(sleeper):
        bits.append("tag not confirmed: check him in Sleeper")
    if reserve is not None and p.gsis_id and p.gsis_id in reserve:
        bits.append("on an NFL reserve list (RES/EXE"
                    + (f", week-{reserve_week} roster)" if reserve_week else ")"))
    return "; ".join(bits) or "no tag"


@dataclass(frozen=True)
class NotableFreeAgent:
    player: Player
    why: tuple[str, ...]
    prior: PriorLine | None
    drop: Drop | None
    ours: float | None            # our projection mean, None when abstained or withheld
    ours_note: str                # why not, when not
    market: float | None          # Sleeper's number this week (pre-kickoff when there is one)
    status: str
    waiver: str
    new: bool                     # entered the pool THIS build
    versus: str = ""
    #: When he entered the pool (carried record to record; None when no
    #: comparable record can say).
    first_seen: datetime | None = None
    #: On the first screen: a transition within ALERT_HOURS (rule #8).
    alert: bool = False
    clock: WaiverClock | None = None

    def record(self) -> dict:
        return {"id": self.player.sleeper_id, "gsis_id": self.player.gsis_id,
                "name": self.player.name, "position": self.player.position,
                "team": self.player.team, "why": list(self.why), "new": self.new,
                "alert": self.alert,
                "first_seen": (None if self.first_seen is None
                               else self.first_seen.isoformat(timespec="seconds")),
                "ours": self.ours, "ours_note": self.ours_note, "market": self.market,
                "status": self.status, "waiver": self.waiver, "versus": self.versus,
                "waiver_phase": None if self.clock is None else self.clock.phase,
                "dropped_by": None if self.drop is None else self.drop.roster_id,
                "dropped_at": None if self.drop is None
                else self.drop.at.isoformat(timespec="seconds"),
                "prior": None if self.prior is None else
                {"games": self.prior.games, "ppg": round(self.prior.ppg, 2),
                 "rank": self.prior.rank}}


@dataclass(frozen=True)
class MarketRow:
    player: Player
    market: float
    why_unprojected: str
    status: str
    versus: str
    gain: float | None            # Sleeper's number minus the weakest eligible starter's
    rank: int | None = None       # Sleeper's rank at his position this week

    def record(self) -> dict:
        return {"id": self.player.sleeper_id, "gsis_id": self.player.gsis_id,
                "name": self.player.name, "position": self.player.position,
                "team": self.player.team, "market": self.market,
                "why_unprojected": self.why_unprojected, "status": self.status,
                "versus": self.versus, "gain": self.gain, "rank": self.rank}


def _versus(value: float | None, w: Starter | None, label: str) -> tuple[str, float | None]:
    if value is None or w is None:
        return "", None
    gain = round(value - w.mean, 2)
    word = "above" if gain > 0 else "below"
    return (f"at {label} {value:.1f}: {abs(gain):.1f} {word} your weakest eligible starter "
            f"({w.name}, {w.mean:.1f})"), gain


def _iso(t: datetime | None) -> str | None:
    return None if t is None else t.isoformat(timespec="seconds")


def _times(raw: object) -> dict[str, datetime]:
    out: dict[str, datetime] = {}
    for k, v in (raw.items() if isinstance(raw, Mapping) else ()):
        try:
            t = datetime.fromisoformat(str(v))
        except (TypeError, ValueError):
            continue
        if t.tzinfo is not None and normalize_id(k):
            out[normalize_id(k)] = t
    return out


@dataclass(frozen=True)
class PreviousWatch:
    """What the previous record knew, for the one carried transition (a pool
    entry, rule #8). `pool` is None when that record cannot be compared: no
    record, a pool built without the player map (empty), or a record older
    than `PREVIOUS_MAX_GAP` (`comparable`). `pool_since` carries either way."""

    pool: frozenset[str] | None = None
    pool_since: Mapping[str, datetime] = field(default_factory=dict)
    generated: datetime | None = None
    #: The previous build's usage rows ("sleeper id:kind" -> first seen, or
    #: None when unknown). None when that record predates the list.
    work_since: Mapping[str, datetime | None] | None = None
    #: The same for the role-at-risk rows ("starter sleeper id:wkN").
    risk_since: Mapping[str, datetime | None] | None = None
    #: RBs a FRESH Sleeper pull tagged Questionable -> since when (None:
    #: unknown). None when that record predates the list.
    risk_tag_since: Mapping[str, datetime | None] | None = None

    @classmethod
    def from_record(cls, record: Mapping[str, object] | None) -> "PreviousWatch":
        if not isinstance(record, Mapping):
            return cls()
        radar = record.get("radar") if isinstance(record.get("radar"), Mapping) else {}
        rows = radar.get("pool") if isinstance(radar.get("pool"), list) else []
        ids = frozenset(normalize_id(r.get("id")) for r in rows
                        if isinstance(r, Mapping) and normalize_id(r.get("id")))
        w = record.get("watch") if isinstance(record.get("watch"), Mapping) else {}
        try:
            generated = datetime.fromisoformat(str(record.get("generated")))
        except (TypeError, ValueError):
            generated = None
        if generated is not None and generated.tzinfo is None:
            generated = None
        def since(raw: object) -> dict[str, datetime | None] | None:
            if not isinstance(raw, Mapping):
                return None
            known = _times(raw)
            return {str(k): known.get(str(k)) for k in raw}
        return cls(pool=ids or None, pool_since=_times(w.get("pool_since")),
                   generated=generated, work_since=since(w.get("work_since")),
                   risk_since=since(w.get("risk_since")),
                   risk_tag_since=since(w.get("risk_tag_since")))

    def comparable(self, now: datetime) -> bool:
        return (self.pool is not None and self.generated is not None
                and timedelta(0) < now - self.generated <= PREVIOUS_MAX_GAP)


@dataclass(frozen=True)
class WorkRow:
    """A pool player named on USAGE, not on any projection (`gridiron.openings`):
    `kind` is "opening" (behind a role vacated this week) or "volume" (already
    a starter's snaps and opportunities). `weight` orders the list: the
    vacated opportunities a game, or his own."""

    player: Player
    kind: str
    why: str
    weight: float
    ours: float | None
    market: float | None
    status: str
    versus: str = ""
    first_seen: datetime | None = None
    alert: bool = False
    #: An opening's place behind the vacated role (1: the next man up). Every
    #: back behind one role has the same `weight`, so this orders them; 0 for
    #: a volume row.
    place: int = 0

    @property
    def key(self) -> str:
        return f"{normalize_id(self.player.sleeper_id)}:{self.kind}"

    def record(self) -> dict:
        return {"id": self.player.sleeper_id, "gsis_id": self.player.gsis_id,
                "name": self.player.name, "position": self.player.position,
                "team": self.player.team, "kind": self.kind, "why": self.why,
                "weight": round(self.weight, 2), "ours": self.ours, "market": self.market,
                "status": self.status, "versus": self.versus, "alert": self.alert,
                "first_seen": _iso(self.first_seen), "place": self.place}


@dataclass(frozen=True)
class FreeAgentWatch:
    notable: tuple[NotableFreeAgent, ...] = field(default=())   # every row, alerts first
    market: tuple[MarketRow, ...] = field(default=())           # every row, highest first
    notes: tuple[str, ...] = field(default=())
    prior_loaded: bool = False
    drops_known: bool = True
    #: When each pool player entered the pool, carried to the next record
    #: (pruned to ALERT_HOURS: older entries alert nothing).
    pool_since: Mapping[str, datetime] = field(default_factory=dict)
    #: Pool players named on usage alone (`WorkRow`), alerts first, then the
    #: biggest opening or workload.
    work: tuple[WorkRow, ...] = field(default=())
    #: "sleeper id:kind" -> when that row first appeared; None when no
    #: comparable record could say. Every current row is carried (no pruning:
    #: the keys ARE the previous build's list).
    work_since: Mapping[str, datetime | None] = field(default_factory=dict)
    #: "team:position" (nflverse) of every role an "opening" row is behind ->
    #: the absences that vacated it (`openings.Vacancy.key`): what makes an
    #: opening alert new.
    vacated: Mapping[str, Sequence[str]] = field(default_factory=dict)
    #: False when the build had no box scores to read usage from.
    work_known: bool = True
    #: RB starters whose role is at risk this week (`RiskRow`), alerts first.
    risk: tuple[RiskRow, ...] = field(default=())
    risk_since: Mapping[str, datetime | None] = field(default_factory=dict)
    #: False when this build had no injury report for the week (or no box
    #: scores): roles at risk are UNKNOWN, not absent.
    risk_known: bool = True
    #: Sleeper's Questionable tags were read (the player pull was FRESH).
    risk_tags_fresh: bool = False
    #: Watched-position players a fresh pull tagged Questionable -> since when
    #: (carried through builds whose pull is stale): "newly" Questionable means
    #: the tag changed between pulls, never that the week did.
    risk_tag_since: Mapping[str, datetime | None] = field(default_factory=dict)
    #: The standing handcuff map (`gridiron.openings.handcuffs`): every RB
    #: starter and the back next in line, with where that back is ("pool",
    #: "yours", "other", "unknown"). Pool backs first. Records, not a move.
    handcuffs: tuple[dict, ...] = field(default=())
    #: Starters whose snap share fell by half or more in the latest game
    #: (`gridiron.openings.workload_collapses`), with who took the work.
    collapses: tuple[dict, ...] = field(default=())

    @property
    def notable_total(self) -> int:
        return len(self.notable)

    @property
    def market_total(self) -> int:
        return len(self.market)

    @property
    def alerts(self) -> tuple[NotableFreeAgent, ...]:
        return tuple(n for n in self.notable if n.alert)

    @property
    def work_alerts(self) -> tuple[WorkRow, ...]:
        return tuple(w for w in self.work if w.alert)

    @property
    def risk_alerts(self) -> tuple[RiskRow, ...]:
        return tuple(r for r in self.risk if r.alert)

    def record(self) -> dict:
        return {"notable": [n.record() for n in self.notable],
                "notable_total": self.notable_total,
                "market": [m.record() for m in self.market],
                "market_total": self.market_total, "notes": list(self.notes),
                "prior_loaded": self.prior_loaded, "drops_known": self.drops_known,
                "pool_since": {k: _iso(v) for k, v in sorted(self.pool_since.items())},
                "work": [w.record() for w in self.work], "work_total": len(self.work),
                "work_known": self.work_known,
                "vacated": {k: list(v) for k, v in sorted(self.vacated.items())},
                "work_since": {k: _iso(v) for k, v in sorted(self.work_since.items())},
                "risk": [r.record() for r in self.risk], "risk_total": len(self.risk),
                "risk_known": self.risk_known, "risk_tags_fresh": self.risk_tags_fresh,
                "risk_tag_since": {k: _iso(v) for k, v in sorted(self.risk_tag_since.items())},
                "risk_since": {k: _iso(v) for k, v in sorted(self.risk_since.items())},
                "handcuffs": list(self.handcuffs), "collapses": list(self.collapses)}


def build_watch(pool: Sequence[Player], *, sleeper_players: Mapping[str, Mapping[str, object]],
                market_of, prior: Mapping[str, PriorLine], prior_season: int | None,
                drops: Mapping[str, Drop], drops_note: str, now: datetime,
                best: Sequence[Player | None], slots: Sequence[str],
                roster: Sequence[Player] = (), ranks: Mapping[str, int] | None = None,
                market_any=None, kickoffs_of=None, slate_ends: Iterable[datetime | None] = (),
                time_unknown_of=None, open_weeks: Iterable[datetime | None] = (),
                extra_notes: Iterable[str] = (),
                out_designations: Iterable[str] = (),
                reserve: set[str] | None = None, reserve_week: int | None = None,
                my_roster_id: int | None = None,
                previous: PreviousWatch | None = None,
                usage_frame: pd.DataFrame | None = None, through_week: int | None = None,
                gsis_of=None, injury_rows: Mapping[str, Mapping] | None = None,
                report_week: int | None = None, holders: Mapping[str, int] | None = None,
                team_kickoff=None, tags_fresh: bool = False,
                team_plays=None) -> FreeAgentWatch:
    """Both lists. `market_of(player)` returns Sleeper's pre-kickoff number
    for him or None (the dashboard's `shadow_number`, which refuses a stale or
    post-kickoff feed) — the number shown and the market list's; the "worth
    a look" test may also use `market_any(player)`, the same week's number
    fetched after his kickoff, so a drop does not vanish while he is locked
    on waivers. `ranks` is `market_ranks` of that feed. `kickoffs_of`
    gives his known games last week, this week and next, `slate_ends` the
    last kickoff of each of those weeks where known, `open_weeks` the weeks
    whose last kickoff is not, and `time_unknown_of` whether his game this
    week has no time (`waiver_clock`). `out_designations`
    are the Sleeper tags that mean he will not play (the dashboard's
    WITHHOLD_DESIGNATIONS). `previous` is the last record's view
    (`PreviousWatch.from_record`). `usage_frame` is the scored, snap-joined
    player-week frame (`gridiron.usage.player_weeks`) read through
    `through_week`, and `gsis_of(sleeper_id)` the crosswalk: together they
    name the pool players with a starter's work or behind a vacated role
    (`gridiron.openings`), on usage alone. `injury_rows` (this week's
    report, `gridiron.weekly.injury_index`; None when no current report)
    and `report_week` drive the role-at-risk rows (`RiskRow`); `holders`
    (sleeper id -> roster id, every league roster) says who holds a
    backup, and `team_kickoff(team)` when a backup outside the pool plays.
    `tags_fresh` (the Sleeper player pull is FRESH) lets a Questionable tag
    put a role-at-risk row up too (owner decision 2026-11-18, #29)."""
    prev = previous or PreviousWatch()
    ranks = ranks or {}
    market_any = market_any or market_of
    kickoffs_of = kickoffs_of or (lambda p: (p.kickoff,))
    time_unknown_of = time_unknown_of or (lambda p: False)
    slate_ends, open_weeks = tuple(slate_ends), tuple(open_weeks)
    outs = {str(x).upper() for x in out_designations}
    window_s = timedelta(hours=ALERT_HOURS)
    notes = ([drops_note] if drops_note else []) + [n for n in extra_notes if n]
    if not prior and not any("box scores" in n for n in notes):
        notes.append("last season's box scores not loaded: 'a starter last season' "
                     "cannot be checked")

    # -- when each pool player entered the pool (the one carried transition)
    ids = [normalize_id(p.sleeper_id) for p in pool]
    compare = prev.comparable(now)
    if ids:
        pool_since = {}
        for sid in ids:
            if compare and sid not in prev.pool:
                pool_since[sid] = now
            elif sid in prev.pool_since:
                pool_since[sid] = prev.pool_since[sid]
    else:                       # no pool this build (no player map): carry, compare nothing
        pool_since = dict(prev.pool_since)

    # -- usage: who already has a starter's work, and who is behind a vacated role
    lines = lines_by_player(usage_frame, through_week=through_week)

    def sits_of(p: Player) -> bool:
        rec = sleeper_players.get(normalize_id(p.sleeper_id)) or {}
        return p.projection.is_withheld or str(rec.get("injury_status") or "").upper() in outs

    vacancies = find_vacancies(sleeper_players, lines, through_week=through_week,
                               gsis_of=gsis_of or (lambda sid: None))
    openings = opening_reasons(pool, sleeper_players, vacancies, lines,
                               sits=sits_of) if lines else {}
    work: list[WorkRow] = []

    notable: list[NotableFreeAgent] = []
    market: list[MarketRow] = []
    window = now - timedelta(days=DROP_WINDOW_DAYS)
    for p in pool:
        sid = normalize_id(p.sleeper_id)
        rec = sleeper_players.get(sid) or {}
        pr = p.projection
        sits = pr.is_withheld or str(rec.get("injury_status") or "").upper() in outs
        if pr.usable and not pr.is_withheld:
            ours, ours_note = float(pr.mean), ""
        elif pr.is_withheld:            # known not to play this week: 0, with why
            ours, ours_note = None, (pr.reasons[-1] if pr.reasons else "withheld")
        else:
            ours, ours_note = None, (pr.reasons[0] if pr.reasons else "not projected")
        mkt = market_of(p)
        seen = mkt if mkt is not None else market_any(p)
        mrank = ranks.get(sid) if seen is not None else None
        status = _status(p, rec, reserve, reserve_week)
        cutoff = STARTER_RANK.get(p.position)       # this week's position, for this week's rank
        w = weakest_starter(best, slots, p.position, roster)
        # -- the market list: abstained, not known to sit, with a pre-kickoff number
        if not pr.usable and not sits and mkt is not None:
            vs, gain = _versus(mkt, w, "Sleeper's")
            market.append(MarketRow(p, round(float(mkt), 2), ours_note, status, vs, gain,
                                    mrank))
        # -- usage rows: never for a player known to sit this week
        if not sits and lines:
            vol = volume_reason(p.position, lines.get(normalize_id(p.gsis_id), ()),
                                through_week)
            for kind, hit in (("opening", openings.get(sid)), ("volume", vol)):
                if hit:
                    vs, _ = _versus(ours if ours is not None else seen, w,
                                    "ours" if ours is not None else "Sleeper's")
                    work.append(WorkRow(p, kind, hit[0], float(hit[1]), ours, seen,
                                        status, vs, place=hit[2] if len(hit) > 2 else 0))
        # -- notable
        why = []
        pl = prior.get(p.gsis_id) if p.gsis_id else None
        if pl is not None and pl.starter:
            why.append(f"a starter last season ({pl.describe(prior_season)})")
        d = drops.get(sid)
        d = d if d is not None and d.at >= window else None
        if d is not None:
            worth = []
            if not sits:                # a player who will not play is never worth it THIS week
                value = ours if ours is not None else seen
                if mrank is not None and cutoff and mrank <= cutoff:
                    worth.append(f"Sleeper ranks him {p.position}{mrank} this week "
                                 f"({seen:.1f})")
                if w is not None and value is not None and w.reached_by(value):
                    worth.append(f"{'ours' if ours is not None else 'Sleeper'} {value:.1f} "
                                 f"reaches your weakest eligible starter ({w.name}, "
                                 f"{w.mean:.1f})")
                role = drop_role_reason(p.position, lines.get(normalize_id(p.gsis_id), ()),
                                        through_week) if lines else ""
                if role:
                    worth.append(role)
            if worth:
                why.append(f"{d.describe(my_roster_id)}, and " + "; ".join(worth))
            elif why:
                why.append(d.describe(my_roster_id))
        if not why:
            continue
        clock = (waiver_clock(d, now, kickoffs=kickoffs_of(p), slate_ends=slate_ends,
                              game_time_unknown=time_unknown_of(p),
                              open_weeks=open_weeks)
                 if d is not None else None)
        waiver = clock.text if clock is not None else (
            "the league's transactions could not be read, so a recent drop is unknown: his "
            "Sleeper card says FREE AGENT or when his waivers clear" if drops_note else
            f"no drop by a league team in the last {DROP_WINDOW_DAYS} days on record: his "
            f"Sleeper card says FREE AGENT or when his waivers clear")
        vs, _ = _versus(None if sits else (ours if ours is not None else seen), w,
                        "ours" if ours is not None else "Sleeper's")
        own = d is not None and my_roster_id is not None and d.roster_id == my_roster_id
        entered = pool_since.get(sid)
        # a league drop alerts on its own clock; an entry into the pool alerts
        # when it is seen (an activation, or a dropped player who only now has
        # a team) — only when this build can see the drops, or it could be the
        # owner's own, and never for a team defense (they leave and re-enter
        # the pool with the advanced model's DEF inputs)
        events = list(clock.events) if clock is not None else []
        if entered is not None and not drops_note and p.position not in ("DEF", "DST"):
            events.append(entered)
        alert = not own and any(timedelta(0) <= now - t <= window_s for t in events)
        notable.append(NotableFreeAgent(p, tuple(why), pl, d, ours, ours_note, seen, status,
                                        waiver, new=entered == now, versus=vs,
                                        first_seen=entered, alert=alert, clock=clock))

    def nkey(n: NotableFreeAgent):
        frac = (n.prior.rank / STARTER_RANK.get(n.prior.position, 30)
                if n.prior and n.prior.rank else 9.0)
        return (0 if n.alert else 1, 0 if n.new else 1, 0 if n.drop else 1, frac,
                -(n.ours if n.ours is not None else (n.market or 0.0)))
    notable.sort(key=nkey)
    market.sort(key=lambda m: -m.market)

    # -- when each usage row first appeared: new against a comparable previous
    # list (alerts, rule #8); carried otherwise; unknown (no alert) when the
    # previous record predates the list or cannot be compared
    prev_rows = prev.work_since if compare else None
    work_since: dict[str, datetime | None] = {}
    rows: list[WorkRow] = []
    for r in work:
        if prev_rows is not None and r.key not in prev_rows:
            since = now
        else:
            since = (prev.work_since or {}).get(r.key)
        work_since[r.key] = since
        rows.append(replace(r, first_seen=since, alert=since is not None
                            and timedelta(0) <= now - since <= window_s))
    roles = {(nflverse_team(r.player.team), str(r.player.position or "").upper())
             for r in rows if r.kind == "opening"}
    vacated = {f"{t}:{pos}": tuple(v.key for v in vacancies.get((t, pos), ()))
               for t, pos in roles}
    rows.sort(key=lambda r: (0 if r.alert else 1, 0 if r.kind == "opening" else 1,
                             -r.weight, r.place, r.player.name))
    if usage_frame is not None and not lines:
        notes.append("no box scores this build: who has a starter's work, and whose role "
                     "opened, cannot be read")

    # -- RB starters whose role is at risk (a watch row; rule #8 transitions)
    risk_known = bool(lines) and injury_rows is not None and report_week is not None
    risks = role_risks(sleeper_players, lines, injury_rows, week=int(report_week),
                       through_week=through_week, gsis_of=gsis_of or (lambda sid: None),
                       tags_fresh=tags_fresh, plays=team_plays) if risk_known else []
    in_pool = {normalize_id(p.sleeper_id): p for p in pool}
    mine = {normalize_id(p.sleeper_id) for p in roster}
    held = {normalize_id(k): v for k, v in (holders or {}).items()}
    prev_risk = prev.risk_since if compare else None
    # Transition state survives any build that cannot read it (rule #8): a
    # stale or missing report keeps every key, and a key of this week that
    # did not fire now (a stale player pull, a kickoff) stays. Weeks before
    # the report's are dropped. The Questionable tag is tracked by player:
    # updated only from a FRESH pull, carried otherwise.
    def key_week(k: str) -> int | None:
        try:
            return int(k.rsplit(":wk", 1)[1])
        except (IndexError, ValueError):
            return None
    carried = {k: v for k, v in (prev.risk_since or {}).items()
               if not risk_known or key_week(k) is None or key_week(k) >= int(report_week)}
    prev_tags = dict(prev.risk_tag_since or {})
    if risk_known and tags_fresh:
        tagged = {normalize_id(sid) for sid, rec in sleeper_players.items()
                  if isinstance(rec, Mapping)
                  and str(rec.get("position") or "").upper() in RISK_POSITIONS
                  and str(rec.get("injury_status") or "").strip().upper()
                  == SLEEPER_QUESTIONABLE}
        tag_since = {sid: prev_tags[sid] if sid in prev_tags else (now if compare else None)
                     for sid in sorted(tagged)}
    else:
        tag_since = prev_tags
    # a fresh pull that no longer tags him: if the tag comes back, that IS new
    cleared = set(prev_tags) - set(tag_since)
    risk_rows: list[RiskRow] = []
    risk_since: dict[str, datetime | None] = {
        k: v for k, v in carried.items() if k.rsplit(":wk", 1)[0] not in cleared}
    for rk in risks:
        bid = rk.backup.sleeper_id if rk.backup is not None else ""
        bp = in_pool.get(bid)
        kick = bp.kickoff if bp is not None else (team_kickoff(rk.team) if team_kickoff else None)
        if kick is not None and kick <= now:
            continue                    # his game has started: nothing left to do
        clock = None
        if not bid and rk.unknown_snaps:
            holder, waiver = "unknown", ("the backs behind him have UNKNOWN snap counts: who "
                                         "is next in line is UNKNOWN")
        elif not bid:
            holder, waiver = "unknown", "no back behind him has played recently"
        elif bp is not None:
            d = drops.get(bid)
            clock = pool_clock(bid, now, d, kickoffs=kickoffs_of(bp), slate_ends=slate_ends,
                               game_time_unknown=time_unknown_of(bp), open_weeks=open_weeks)
            holder, waiver = "pool", clock.text
        elif bid in mine or (my_roster_id is not None and held.get(bid) == my_roster_id):
            holder, waiver = "yours", "on your roster"
        elif bid in held:
            holder, waiver = "other", f"held by roster #{held[bid]}: not available"
        else:
            holder, waiver = "unknown", ("not in the league's pool or on a roster in this "
                                         "snapshot: check his Sleeper card")
        if rk.key in carried and not (rk.kind == KIND_QUESTIONABLE
                                      and rk.starter.sleeper_id in cleared):
            since = carried[rk.key]
        elif prev_risk is None:
            since = None                # no comparable record: unknown, never NEW
        elif rk.kind == KIND_QUESTIONABLE:
            # first seen when the TAG was: a tag carried into a new week is old
            since = tag_since.get(rk.starter.sleeper_id)
        else:
            since = now
        risk_since[rk.key] = since
        risk_rows.append(RiskRow(rk, holder, waiver, clock, since,
                                 since is not None and timedelta(0) <= now - since <= window_s))
    risk_rows.sort(key=lambda r: (0 if r.alert else 1, {"pool": 0, "yours": 1}.get(r.holder, 2),
                                  -(r.risk.backup.snap_pct if r.risk.backup else 0.0)))

    # -- the standing handcuff map and workload collapses (records only; the
    # alert job decides what is new from what it has already posted)
    def where(bid: str) -> tuple[str, str]:
        bp = in_pool.get(bid)
        if bp is not None:
            clock = pool_clock(bid, now, drops.get(bid), kickoffs=kickoffs_of(bp),
                               slate_ends=slate_ends, game_time_unknown=time_unknown_of(bp),
                               open_weeks=open_weeks)
            return "pool", clock.text
        if bid in mine or (my_roster_id is not None and held.get(bid) == my_roster_id):
            return "yours", "on your roster"
        if bid in held:
            return "other", f"held by roster #{held[bid]}: not available"
        return "unknown", "not in the league's pool or on a roster in this snapshot"

    def back(b):
        if b is None:
            return None
        holder, waiver = where(b.sleeper_id)
        return {"id": b.sleeper_id, "gsis_id": b.gsis_id, "name": b.name,
                "snap_pct": b.snap_pct, "holder": holder, "waiver": waiver}

    cuff_rows: list[dict] = []
    collapse_rows: list[dict] = []
    if lines and through_week is not None:
        wk = int(report_week) if report_week is not None else int(through_week) + 1
        for h in handcuffs(sleeper_players, lines, injury_rows, week=wk,
                           through_week=through_week, gsis_of=gsis_of or (lambda sid: None)):
            cuff_rows.append({"team": h.team, "starter": back(h.starter),
                              "starter_opps": round(h.starter_opps, 1),
                              "backup": back(h.backup), "runner_up": back(h.runner_up),
                              "committee": h.committee, "unknown_snaps": list(h.unknown_snaps)})
        for c in workload_collapses(sleeper_players, lines, injury_rows, week=wk,
                                    through_week=through_week,
                                    gsis_of=gsis_of or (lambda sid: None)):
            collapse_rows.append({"key": c.key, "week": c.week, "team": c.team,
                                  "starter": back(c.starter),
                                  "last_snap_pct": c.last_snap_pct,
                                  "backup": back(c.backup), "runner_up": back(c.runner_up),
                                  "committee": c.committee,
                                  "unknown_snaps": list(c.unknown_snaps)})
    order = {"pool": 0, "yours": 1, "other": 2, "unknown": 3}
    cuff_rows.sort(key=lambda r: (order.get((r["backup"] or {}).get("holder"), 4),
                                  -r["starter_opps"], r["team"]))
    return FreeAgentWatch(tuple(notable), tuple(market), tuple(notes),
                          prior_loaded=bool(prior), drops_known=not drops_note,
                          pool_since={k: v for k, v in pool_since.items()
                                      if now - v <= window_s},
                          work=tuple(rows), work_since=work_since, vacated=vacated,
                          work_known=bool(lines),
                          risk=tuple(risk_rows), risk_since=risk_since, risk_known=risk_known,
                          risk_tags_fresh=risk_known and tags_fresh, risk_tag_since=tag_since,
                          handcuffs=tuple(cuff_rows), collapses=tuple(collapse_rows))
