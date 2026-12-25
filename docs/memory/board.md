# Board and Game Day invariants

Moved verbatim from CLAUDE.md's "Decision board" line (2026-09-30) to keep
that file under its line budget; CLAUDE.md keeps a headline and a pointer.

A pickup is a move ONLY if it improves THIS WEEK's lineup (`gridiron.waivers`):
no cross-position "depth", bench-only adds are research, an acquisition is
CONDITIONAL (availability UNVERIFIED); the Free Agent Radar (`gridiron.radar`,
under the Action Desk) verdicts every projected pool player; rollover = "no
comparison".

IR-slot lock (2026-11-15, ADR-0002, `gridiron.irslot`): a player in the IR
slot whose tag is not in `league_config.IR_ELIGIBLE_DESIGNATIONS` (verified
against Sleeper's `reserve_allow_*`) makes Sleeper block every lineup move,
add and drop. First-screen `_ir_alert` above every other alert, with the
deadline (the first kickoff among ALL rostered players, not 1 PM) and the
tags' as-of. Record `ir_traps`; review header; pre-flight flag from the live
week-stats tag. Unknown tag = flagged. Standing blocker, not a transition.

Usage before projections (2026-11-08, `gridiron.openings`, own list
`#work` under the radar, own first-screen alert): every pool player whose
last 3 games average a starter's snaps AND opportunities (RB 40%/10, WR
65%/6, TE 60%/4), and the 2 pool players highest on Sleeper's depth chart
behind a role vacated THIS week (recent work, last line within 2 weeks, by a
player Sleeper designates Out/IR/PUP/SUS/NA/Doubtful — never Questionable —
or lists on another team or none), next man up first (record `place`: both
carry the same `weight`). Ids through the crosswalk only. A row
alerts 48 h from first seen against a comparable record carrying
`work_since`; a legacy record alerts nothing.

Starter feed record (2026-11-18, #29 item 2 option B, `shadow.starter_feed_block`):
every build's record key `starter_feed` holds Sleeper's projection for each
RB starter at 45%+ of snaps (`openings.high_snap_starters`, the role-at-risk
subset), owned or not: LISTED with a number (0 is a number), ABSENT from a
full feed, or UNKNOWN (no feed, another week's, a thin RB list = a failed
fetch). Each entry has its fetched-at time and `pre_kickoff`, where None
means unknown. Record-only: no alert, gate, projection or grade reads it, and
it is never rendered into the public HTML. The cloud keeps ~10 h of records,
so `dashboard.py --feed-log` appends each starter-week's CHANGES to a carried
log (`.carry/starter_feed/season<YYYY>.csv`, staged into the artifact as
`ledger/starter_feed/`). `scripts/research/feed_reaction.py --log` times a
drop by Sleeper's fetch time against kickoff; a week with no known answer is
"unanswered", never a miss.

A free agent the radar cannot rank is still NAMED (2026-10-21,
`gridiron.notable`, docs/research/RETURNER_BACKTEST.md): last season's
starters (league ppg rank within LAST season's position, 4+ games) and drops
by this league's teams in the last 10 days (the snapshot's `transactions`)
that Sleeper ranks a starter or that reach the owner's weakest eligible
starter (an empty slot counts as 0; never a player designated Out), each
with status, ours/Sleeper, and the waiver clock from the league's settings
(`waiver_clock`: waivers 2 days, then a free agent until his kickoff — or
the week's last kickoff, with no game of his own — then locked until the
Wednesday run, then free; "his Sleeper card is the
authority"). The first-screen alert is a transition, 48 h each, read off
this build's data: each change of that clock; the one carried comparison
(`PreviousWatch`) is a pool entry (never a team defense), against a
previous record under 24 h old with a pool, only while the drops are known.
Never the owner's own drop. "Can't project — Sleeper's number" lists every
ABSTAINED pool player Sleeper projects, labelled as Sleeper's; withheld or
Sleeper-Out players are never on it. Neither list is a move, and no returner
number of ours is served (the backtest cleared its bar and still
under-projects last season's starters).

Game Day (`scripts/weekly/gameday.py`, scenarios A-F in `gameday_scenarios.py
--screenshot --browser`): platform actuals only, game status OBSERVED or
UNKNOWN (never inferred from the clock), every archived move re-judged NOW by
player id against freshness, slot eligibility, designation, placement and
lock (the archive's ACTIONABLE is history, not authority), no live win odds,
and a one-tap read-only refresh inside the artifact file itself.

Injury TAGS (2026-12-25, `gridiron.designations`): read from Sleeper's weekly
projection rows (`player.injury_status`; the feed `gridiron.shadow` already
pulls, every build in the 3 h before a kickoff), dated 20 min before the fetch
because Sleeper caches its answers; ids, names, teams and positions stay with
the once-a-day player map. The 6 h game-day limit is unchanged and covers
December Saturdays. A player the feed does not list is UNREAD once the map is
past the limit: no number, never "healthy"; if his last tag would sit him, a
starter gets a "check him in Sleeper" card. The page as a whole still reads
FRESH, so code that uses ONE player's tag must ask `designations.unread`. A feed with too few players or
tags is not used, and the gate judges the map's own age as before.
`tests/test_designations.py` replays whole game days and fails if any
kickoff's last board has no advice or tags from before the inactives.

The page's NUMBER (2026-10-15, docs/research/STACK_SERVING.md): for a
QB/RB/WR/TE whose pre-kickoff Sleeper projection is in the cache and under
36 h old, `stack_v1` (the mix of advanced_v1 and that number, mean scale);
advanced_v1 otherwise and for K/DEF; the usage baseline when the advanced
inputs are missing or stale; NO number for a skill player a complete fresh
feed omits (`feed_absence`; never 0, the reason is shown). Every record row says which (`system`), the
status line counts how many got the stack, and `contenders` keeps
`baseline_v1`, `adv_v1` and `stack` for the shoot-out. A number fetched after
the player's kickoff is never stacked (the grader's own pre-kickoff rule).

## Alerts (2026-11-29)
- `scripts/weekly/alerts.py build --fetch` (render job) -> `alerts.json`; the `notify` job
  (`issues: write`, stdlib only) posts NEW keys to the "Gridiron alerts" issue and ntfy
  (`GRIDIRON_NTFY_TOPIC`). The issue's comment markers are the dedupe ledger, never the cache.
- `post --test` / dispatch `alert_test` is the delivery test; `status` is the health route.
- A role opening is keyed by the ABSENCE (`opening:{team}:{pos}:s{season}:{id}:wk{last line}`, one
  key per player out; record `watch.vacated`), never the board's week: still out next week is not
  news, a second player out at the role is.
- Research only: an alert names a drop to check and the deadline (injury news: only when it
  names a free backup); nothing is submitted.
- 2026-12-04: the watch's notable rows (`alert` true) post too, key `notable:{id}:{when}`; a
  league drop is notable when he had a real role in his last 2 weeks (`notable.DROP_ROLE_*`,
  volume only; thresholds an owner decision). ROS rows flag `no game since wkN` (`ros.IDLE_FLAG_GAMES`).
- Byes ahead (`gridiron.holes`): a best-lineup starter's proven bye in the next 3 weeks with no
  bench cover alerts once (`hole:{id}:s{season}w{week}`) and is listed in the weekly review.
- 2026-12-25: a trending add is held when the same player was sent as trending in the last 72 h
  (`TREND_QUIET_HOURS`, read off the ledger comments' build times): the week in its key turns
  over early Tuesday and re-sent Monday night's list.
- After the league's last week (`ros.HORIZON_END`, 17) or once Sleeper says `post` or `off`, one
  closing alert (`season-over:s{season}`) replaces every other and no feed is read.
