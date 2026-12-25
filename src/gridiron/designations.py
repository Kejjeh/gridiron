"""Injury tags read from Sleeper's weekly projection rows.

The page's status tags used to come only from Sleeper's full player map, which
Sleeper asks to be fetched once a day at most (`gridiron.sleeper
.player_map_budget`). On a game day a tag is trusted for six hours, so one
fetch a day could not cover a day whose kickoffs run from 1:00 to 8:20 PM ET:
from Sept 24 to Dec 24, 2026 the last board before a kickoff still had lineup
advice at 26 of 83 kickoffs, and never at all four of a Sunday.

Every row of the weekly projections feed carries the player's
`injury_status`, and the board downloads that feed anyway
(`gridiron.shadow`), before every kickoff. So the TAG comes from whichever of
the two was read last, and the map stays what Sleeper offers it as: ids,
names, teams and positions. The age limit is not widened; the tags are
younger.

What a row's absence means, and it is never "healthy" (rule #11): the feed
lists the players Sleeper projects that week. A player it does not list keeps
the map's last tag. Once the map is past the limit that tag is UNREAD
(`unread`): the page gives him no number, so no move can rest on it. The page
as a whole still reads FRESH, so every place that uses one player's tag to
decide something has to ask `unread` about him.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

from gridiron.freshness import SourceFreshness, Status, assess

#: The source whose age is the age of the page's tags (freshness.CADENCES).
SOURCE = "sleeper_players"
#: A real week lists hundreds of players and tags over a hundred. Under either
#: floor the feed is a failed fetch or a changed shape, not a healthy league.
MIN_LISTED = 300
MIN_TAGGED = 40
#: Sleeper answers from a cache it keeps for 10 minutes and may serve for 10
#: more while it refreshes (headers read 2026-12-25), so a tag can be this much
#: older than the request that fetched it. The page dates it by the worst case.
CACHE_LAG = timedelta(minutes=20)
#: Past this the map's teams and positions are too old to put new tags on.
MAX_MAP_AGE_HOURS = 72.0
#: On a player record: why his tag could not be read. Absent when it was.
UNREAD = "tag_unread"


@dataclass(frozen=True)
class TagRead:
    """Where this page's tags came from. Counts only: it goes in public logs."""

    used: bool
    reason: str
    listed: int = 0
    tagged: int = 0
    changed: int = 0        # tags that differ from the player map's

    def line(self) -> str:
        if not self.used:
            return f"injury tags: from the player map ({self.reason})"
        return (f"injury tags: from the projections feed, {self.reason} "
                f"({self.listed} players listed, {self.tagged} tagged, "
                f"{self.changed} different from the player map)")


def row_tag(row: Mapping[str, object]) -> tuple[str, str] | None:
    """(tag, body part) from one projection row, or None when the row does not
    say. A null tag on a row that has the field is an answer: no tag."""
    player = row.get("player")
    if not isinstance(player, Mapping) or "injury_status" not in player:
        return None
    return (str(player.get("injury_status") or "").strip(),
            str(player.get("injury_body_part") or "").strip())


def _tag(rec: Mapping[str, object]) -> str:
    return str(rec.get("injury_status") or "").strip().upper()


def unread(rec: Mapping[str, object] | None) -> str:
    """Why this player's tag could not be read, or ""."""
    return str((rec or {}).get(UNREAD) or "")


def refresh(players: Mapping[str, Mapping[str, object]],
            sources: Sequence[SourceFreshness], feed: Mapping[str, object] | None,
            *, now: datetime) -> tuple[dict, list[SourceFreshness], TagRead]:
    """The player records and sources with the newest tags put in.

    `feed` is `gridiron.shadow.read_shadow`'s blob for the week. Whatever is
    wrong with it, the answer is the inputs unchanged and the reason, so the
    gate judges the map's own age exactly as it did before."""
    players, sources = dict(players), list(sources)

    def keep(why: str) -> tuple[dict, list[SourceFreshness], TagRead]:
        return players, sources, TagRead(False, why)

    mapped = next((s for s in sources if s.name == SOURCE), None)
    if not players or mapped is None or mapped.status is Status.MISSING or mapped.as_of is None:
        return keep("no player map to put tags on")
    tags = (feed or {}).get("tags")
    read_at = (feed or {}).get("fetched_at_dt")
    if not isinstance(tags, Mapping) or not isinstance(read_at, datetime):
        return keep("no projections feed with tags for this week")
    if read_at > now + timedelta(minutes=5):
        return keep("the feed is stamped after this machine's clock")
    dated = read_at - CACHE_LAG
    if dated <= mapped.as_of:
        return keep("it was read after the feed")
    if now - mapped.as_of > timedelta(hours=MAX_MAP_AGE_HOURS):
        return keep(f"it is over {MAX_MAP_AGE_HOURS:.0f} h old, too old for teams and positions")
    tagged = sum(1 for t in tags.values() if t[0])
    if len(tags) < MIN_LISTED or tagged < MIN_TAGGED:
        return keep(f"the feed lists {len(tags)} players and {tagged} tags, too few to believe")
    judged = assess(SOURCE, now=now, as_of=dated, rows=mapped.rows)
    if judged.status is not Status.FRESH:
        return keep(f"the feed is no fresher: {judged.reason}")

    pulled = f"{mapped.as_of.astimezone(timezone.utc):%Y-%m-%d %H:%M UTC}"
    too_old = mapped.status is not Status.FRESH
    changed = 0
    for sid, rec in players.items():
        hit = tags.get(sid)
        if hit is not None:
            new = {**rec, "injury_status": hit[0] or None, "injury_body_part": hit[1] or None}
            changed += _tag(rec) != _tag(new)
            players[sid] = new
        elif too_old:
            players[sid] = {**rec, UNREAD: (
                f"Sleeper's projections feed does not list him, so his injury tag could "
                f"not be read since the player map of {pulled}; verify his status in Sleeper")}
    fresh = replace(judged, reason=f"tags at most {_span(now - dated)} old; names, teams and "
                                   f"positions from the player map of {pulled}")
    return (players, [fresh if s.name == SOURCE else s for s in sources],
            TagRead(True, f"at most {_span(now - dated)} old", len(tags), tagged, changed))


def _span(age: timedelta) -> str:
    minutes = max(0, int(age.total_seconds() // 60))
    return f"{minutes} min" if minutes < 120 else f"{minutes // 60} h"
