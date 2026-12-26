"""Week selection for the offline renderers, after validating the snapshot."""
import sys
from collections.abc import Mapping

EXIT_SEASON_OVER = 4  # dashboard-artifact.yml treats only this exit as a normal stop.


def resolve_render_week(state: Mapping, explicit_week: int | None, *,
                        dispatched_week: int | None = None,
                        matchup_week: int | None = None) -> int | None:
    """Return None only for a known non-regular season without a requested week.

    Game Day defaults to the week whose matchups were fetched. That cached
    number is no more an explicit request than Sleeper's restarted week 1.
    Missing or unfamiliar season types keep the old week and refusal rules.
    """
    week = int(explicit_week or dispatched_week or matchup_week or state.get("week") or 0)
    kind = state.get("season_type")
    if explicit_week is None and dispatched_week is None and kind in ("pre", "post", "off"):
        # An absent week is a broken snapshot. An observed zero is normal between seasons.
        if state.get("week") in (None, "") or week < 0:
            return 0
        print(f"No in-season week to report: Sleeper season_type is {kind!r}. "
              "Pass --week for a past week.", file=sys.stderr)
        return None
    return week
