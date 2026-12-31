"""Week selection for the offline renderers, after validating the snapshot."""
import argparse
import sys
from collections.abc import Mapping

EXIT_SEASON_OVER = 4  # dashboard-artifact.yml treats only this exit as a normal stop.

#: Sleeper numbers the regular season 1-18 and runs playoff weeks past it.
#: The ceiling is deliberately loose and the floor is not: week 0 and negative
#: weeks are not weeks, and anything outside the range is refused rather than
#: clamped, because a clamped week renders a confident page about the wrong
#: games.
WEEK_MIN, WEEK_MAX = 1, 22


def requested_week(text: str) -> int:
    """argparse type for `--week`: a real week, or exit 2 before anything is read.

    0 is refused, not taken as "no week given": the snapshot's own week is what
    leaving `--week` out means, and outside the season that week is not one.
    """
    week = int(text)
    if not WEEK_MIN <= week <= WEEK_MAX:
        raise argparse.ArgumentTypeError(
            f"{text!r} is outside weeks {WEEK_MIN}-{WEEK_MAX}")
    return week


def resolve_render_week(state: Mapping, explicit_week: int | None, *,
                        dispatched_week: int | None = None,
                        matchup_week: int | None = None) -> int | None:
    """Return None only for a known non-regular season without a requested week.

    Game Day defaults to the week whose matchups were fetched. That cached
    number is no more an explicit request than Sleeper's restarted week 1.
    A requested week is returned as it is, so an unusable one is never
    replaced by the cached week.
    Missing or unfamiliar season types keep the old week and refusal rules.
    """
    requested = dispatched_week if explicit_week is None else explicit_week
    if requested is not None:
        return requested
    week = int(matchup_week or state.get("week") or 0)
    kind = state.get("season_type")
    if kind in ("pre", "post", "off"):
        # An absent week is a broken snapshot. An observed zero is normal between seasons.
        if state.get("week") in (None, "") or week < 0:
            return 0
        print(f"No in-season week to report: Sleeper season_type is {kind!r}. "
              "Pass --week for a past week.", file=sys.stderr)
        return None
    return week
