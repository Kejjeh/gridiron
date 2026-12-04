"""Lineup holes in the weeks ahead: a starter on a bye nobody on the bench
can cover.

2026-12-03: a kicker's bye left the K slot EMPTY on game week, and a tight
end's week-14 bye had no bench cover; both were knowable weeks earlier from
the schedule. This reads the board's record only (the best lineup, the
roster, and the ROS block's PROVEN byes, `gridiron.ros` via
`gridiron.lineup.proven_byes`) and names, for each of the next weeks, every
starter on a bye and the bench player who can take his slot, or that none
can. A player with no ROS row has an UNKNOWN bye: he is listed, never
assumed to play. Planning only: nothing here is a move, and each week's
lineup is still the board's call that week. Standard library only.

2026-12-04: an open hole also names that week's best free agents (`Filler`),
ranked by their ROS line for THAT week (opponent included), never by the
season total. Only rows the ROS block labels FA, at a position the slot
takes, with a game that week. Availability is UNVERIFIED (claim-only until a
waiver clears) and a flag such as an idle player's is shown, never used to
re-rank. Points, not ΔP(win).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

#: How many weeks after the board's week are checked.
WEEKS_AHEAD = 3
#: How many free agents an open hole names.
FILLERS = 3
#: Which roster positions can fill each lineup slot.
SLOT_POSITIONS: dict[str, frozenset[str]] = {
    "QB": frozenset({"QB"}), "RB": frozenset({"RB"}), "WR": frozenset({"WR"}),
    "TE": frozenset({"TE"}), "FLEX": frozenset({"RB", "WR", "TE"}),
    "SUPER_FLEX": frozenset({"QB", "RB", "WR", "TE"}), "K": frozenset({"K"}),
    "DST": frozenset({"DEF", "DST"}), "DEF": frozenset({"DEF", "DST"}),
}


@dataclass(frozen=True)
class Filler:
    """A free agent who could take an open slot in one week, by that week's line."""
    sleeper_id: str
    name: str
    team: str
    opponent: str
    points: float
    flag: str = ""

    def describe(self) -> str:
        return (f"{self.name} ({self.team} vs {self.opponent}, {self.points:.1f}"
                + (f"; {self.flag}" if self.flag else "") + ")")


@dataclass(frozen=True)
class Hole:
    week: int
    slot: str
    starter_id: str
    starter: str
    cover_id: str = ""          # the bench player who can take the slot, "" when none
    cover: str = ""
    fillers: tuple[Filler, ...] = ()     # open holes only: that week's best free agents

    @property
    def open(self) -> bool:
        return not self.cover_id

    def describe(self) -> str:
        head = f"Week {self.week}: {self.starter} ({self.slot}) is on bye"
        if self.cover_id:
            return f"{head}; {self.cover} on your bench can take the slot."
        text = f"{head} and nobody on your bench can play {self.slot}: plan a pickup."
        if self.fillers:
            return (text + f" Best free agents that week (ROS points for week {self.week}, "
                    "availability UNVERIFIED): "
                    + ", ".join(f.describe() for f in self.fillers) + ".")
        return text + " The ROS block has no free agent with a projected game that week."


def _week_line(raw: object, week: int) -> tuple[str, float] | None:
    """(opponent, points) from a ROS row's `weeks` text ("13:MIA:12.59 ..."),
    or None when he has no line that week."""
    for tok in str(raw or "").split():
        parts = tok.split(":")
        if len(parts) == 3 and parts[0].isdigit() and int(parts[0]) == week:
            try:
                return parts[1], float(parts[2])
            except ValueError:
                return None
    return None


def _flag(row: Mapping) -> str:
    try:                                   # the ROS module's own rule, lazily (pandas)
        from gridiron.streaming import idle_flag
    except ImportError:                    # pragma: no cover - stdlib-only callers
        return ""
    return idle_flag(row)


def _fillers(record: Mapping, slot: str, week: int, mine: set[str],
             n: int = FILLERS) -> tuple[Filler, ...]:
    ok = SLOT_POSITIONS.get(slot, frozenset({slot}))
    found = []
    for p in (record.get("ros") or {}).get("players") or ():
        sid = str(p.get("sleeper_id"))
        if (str(p.get("held_by") or "") != "FA" or sid in mine
                or str(p.get("position") or "").upper() not in ok):
            continue
        line = _week_line(p.get("weeks"), week)
        if line is None:
            continue
        found.append(Filler(sid, str(p.get("name") or sid), str(p.get("team") or ""),
                            line[0], line[1], _flag(p)))
    found.sort(key=lambda f: (-f.points, f.sleeper_id))
    return tuple(found[:n])


def _byes(record: Mapping) -> dict[str, set[int] | None]:
    """sleeper id -> his proven bye weeks from the ROS block; a player in the
    block with no byes has none ahead."""
    out: dict[str, set[int] | None] = {}
    for p in (record.get("ros") or {}).get("players") or ():
        raw = str(p.get("byes") or "").strip()
        weeks = set()
        for tok in raw.replace(" ", "").split(","):
            if tok.isdigit():
                weeks.add(int(tok))
        out[str(p.get("sleeper_id"))] = weeks
    return out


def lineup_holes(record: Mapping, *, weeks_ahead: int = WEEKS_AHEAD
                 ) -> tuple[list[Hole], list[str]]:
    """(the byes ahead among the board's best lineup, each with its cover or
    none; notes on what is UNKNOWN). Weeks run from the board's week + 1
    through the ROS horizon."""
    notes: list[str] = []
    week = record.get("week")
    ros = record.get("ros") or {}
    end = ros.get("through_week")
    if not isinstance(week, int) or not isinstance(end, int):
        return [], ["no week or ROS horizon in this record: byes ahead UNKNOWN"]
    byes = _byes(record)
    if not byes:
        return [], ["no ROS block in this record: byes ahead UNKNOWN"]
    roster = {str(p.get("sleeper_id")): p for p in record.get("roster") or ()}
    slots: Sequence[str] = record.get("slots") or ()
    best: Sequence = record.get("best_lineup") or ()
    starters = [(str(s), str(sid)) for s, sid in zip(slots, best) if sid]
    started = {sid for _, sid in starters}
    bench = [p for sid, p in roster.items()
             if sid not in started and str(p.get("lineup") or "") == "BENCH"]
    unknown = sorted({str(roster.get(sid, {}).get("name") or sid)
                      for sid in list(started) + [str(p.get("sleeper_id")) for p in bench]
                      if byes.get(sid) is None})
    if unknown:
        notes.append("bye UNKNOWN (no ROS row), never assumed to play: " + ", ".join(unknown))

    holes: list[Hole] = []
    for v in range(int(week) + 1, min(int(week) + weeks_ahead, int(end)) + 1):
        out = [(slot, sid) for slot, sid in starters if v in (byes.get(sid) or set())]
        # narrow slots first, so a FLEX bye never takes the only TE
        out.sort(key=lambda t: len(SLOT_POSITIONS.get(t[0], frozenset())))
        used: set[str] = set()
        for slot, sid in out:
            ok = SLOT_POSITIONS.get(slot, frozenset({slot}))
            cover = next((p for p in bench
                          if str(p.get("sleeper_id")) not in used
                          and str(p.get("position") or "").upper() in ok
                          and byes.get(str(p.get("sleeper_id"))) is not None
                          and v not in byes[str(p.get("sleeper_id"))]), None)
            name = str(roster.get(sid, {}).get("name") or sid)
            if cover is None:
                holes.append(Hole(v, slot, sid, name,
                                  fillers=_fillers(record, slot, v, set(roster))))
            else:
                used.add(str(cover.get("sleeper_id")))
                holes.append(Hole(v, slot, sid, name, str(cover.get("sleeper_id")),
                                  str(cover.get("name") or cover.get("sleeper_id"))))
    return holes, notes
