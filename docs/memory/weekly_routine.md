# Weekly routine

The loop the owner and Claude run every week, as four skills in
`.claude/skills/` (rule #12's names; `tests/test_skill_registry.py` keeps them
honest). Every step is read-only: nothing dispatches a workflow, calls
Sleeper's player map, or submits anything to the league.

| when | skill | command |
|---|---|---|
| any time | roster-audit | `PYTHONPATH=src python scripts/weekly/fetch_record.py`, then `scripts/weekly/weekly_review.py --record <path>` |
| Tue-Sat | waiver-board | `weekly_review.py --record <path> --ranks <csv> --watch "Name,POS"` |
| Tue-Sat | move-plan | `scripts/weekly/move_check.py --record <path> --leaders 8` (roster holes), then `--add/--drop` pre-flight of every move; again Friday after designations |
| game days | live-check | `move_check.py --record <path> --leaders 8` while games run; a scheduled follow-up after the late games |
| on a miss | miss-postmortem | trace the player through `data/outputs/cloud/*/` records, fix in code, check on the real records, ship |
| before kickoffs | start-sit | `weekly_review.py --record <path>` (Action Desk + "Projection vs actual usage") |
| Tue after the week | decision-log | automatic in the cloud (`grade_week.py --finished`); by hand to record moves: `scripts/weekly/grade_week.py --week W --archives <path> --before <Sunday kickoff> --actuals-nflverse [--acted KEY]` |

## What each piece adds

- **Usage in the record** (`gridiron.trends`, record key `usage`): for every
  rostered and available player with a stat line, the last 4 weeks of league
  points, snap share, opportunities, targets, target share and carries, plus
  a trend label. The label is volume-only (rule #6): the last 2 games vs the
  earlier ones in the window; RISING at >= +25% opportunities or >= +15 pp
  snap share, FALLING at <= -25% or <= -15 pp, MIXED when both fire, TOO FEW
  GAMES under 3 games. Nothing reads it for a projection.
- **Weekly review** (`scripts/weekly/weekly_review.py`): one markdown read of
  a record — header and gates, the Action Desk, start/sit swaps where the
  projection and the trend disagree (flagged, never overridden), roster
  usage, free agents (page verdicts, available RISING roles, watch list),
  outside rankings, and the Sleeper checks. Output goes to stdout or
  `data/outputs/review/` (gitignored).
- **Outside rankings** (`gridiron.external_ranks`): screenshots transcribed
  to `data/outputs/review/ranks/<source>_<date>.csv`
  (`rank,name,position,team,value`). The one place names become ids:
  exact normalised name + position against the roster and available pool
  only; AMBIGUOUS resolves to nobody; TEAM DIFFERS is shown for a person.
- **Fetch** (`scripts/weekly/fetch_record.py`): the `dashboard` artifact of the
  newest successful cloud build that kept one (none do outside the season), unpacked under `data/outputs/cloud/`
  (gitignored). Uses the owner's `gh` login when present.
- **Grading** (`scripts/weekly/grade_week.py`): `grade_archive` on one
  archive per week, actuals by gsis id, and one aggregate row per week in
  `data/ledger/grades/season<YYYY>.csv` (committed; counts only). Two rates,
  never merged: `agree/scorable` (advice the page endorsed) and
  `direction_agree/direction_n` (the projection's direction, including
  withheld comparisons — the page withholds most of game day). Since #28
  (owner, 2026-11-18): one counted comparison per lineup slot a week; a
  waiver add is graded against the starter it would displace (signed by
  `lineup_gain`, an empty slot = 0), never the drop; team defenses grade
  from `DEF:<team>`; the split columns `ss_direction_*` and `wv_direction_*`
  are shown apart on the Report card. Rows graded before #28 have blank
  split columns and stay pooled, labelled, never mixed in.
  A displaced starter with no stat line scores 0 only when the board had
  projected him at exactly 0 (owner decision 2026-12-25, #39 option B); one
  with a real projection leaves the waiver call ungradeable.
- **Cloud grading** (`gridiron.grading`, `grade_week.py --finished`): every
  build pins one board per week (the latest built before the Sunday early
  kickoff; the cloud keeps only ~10 h of records, so the pin is what lets a
  Tuesday grade exist), grades each week once it is final in the schedule,
  from the season cache the pull step already holds, and never regrades a
  week that has a row. The ledger rides the carry store (`.carry/grades/`),
  and the `save_grades` job gets it as text and commits the weeks the
  repository lacks
  (`scripts/cloud/save_grades.py`; a changed `FIELDS` header has to be
  committed by hand first). Correct a committed row by editing it: a deleted
  one comes back from the store. The board renders it as the **Report card**.
- **Board trend chips**: each roster row shows the `usage` trend label, a
  bar sparkline of opportunities per week (a week with no line is a gap,
  not a zero) and the last game's snaps; free-agent rows carry the chip too.
- **Live Sleeper comparison** (`gridiron.shadow`): the pull step records
  Sleeper's weekly projections (outside the manifest; gates nothing); the
  record's `shadow` block holds each player's number and whether it was
  captured before the player's kickoff; `grade_week.py` prints and stores a weekly
  shoot-out — baseline vs Sleeper vs their average, start/sit pairwise rate
  and MAE on the same pre-kickoff players — and the season line accumulates
  it. This is the forward test that decides which projection drives the page.
- **Projection model** (`gridiron.models.advanced`, `advanced_v1`): from week
  4 the page's projection is the baseline refined by advanced stats; the
  record's `projection_model` says which model ran, and `contenders` holds
  the old baseline and the stack (advanced + Sleeper) for the shoot-out.
  Kickers are refined the same way; team defenses are projected by team
  (no baseline existed) and free-agent defenses join the radar pool.
  `grade_week.py --actuals-nflverse` also grades K and DEF, each in its own
  shoot-out (`k_*` / `def_*` ledger columns; DEF actuals keyed `DEF:<team>`).
- **Rest of season** (`gridiron.ros`, `ros_v1`): every build's record carries
  a `ros` block (top of every position + all of mine; other rosters shown as
  `rostered`, never by manager). `weekly_review.py` shows a ROS column and a
  `## Rest of season` section (mine vs the best free agents per position).
  Full tables with managers' names, locally:
  `PYTHONPATH=src python scripts/weekly/ros_rankings.py [--nflverse]` ->
  `data/outputs/review/ros_weekNN.md/.csv` (gitignored). Method per
  position chosen by season-fold CV (docs/research/ROS_BACKTEST.md); a
  reserve-list stint on the official weekly roster is 0 for its first four
  games (NFL minimum) and flagged `IR since wkN`, never guessed beyond
  (docs/research/ROLE_CHANGE_BACKTEST.md); ROS is
  points, not ΔP(win) — holds, drops and trades, never a lineup call.
- **Streaming plan** (`gridiron.streaming`, TE-09/K-13/DEF-13): `ros_rankings.py`'s `## Streaming plan` — TE, K, DEF week by week (`--stream 12-14`), planning, not a move.

## First real grade (2026-09-30, week 3, board of 09-27 13:06Z)

24 comparisons graded, 6 ungradeable; 0 endorsed (every comparison was
withheld or rested on an unverified add); projection direction 8/24; roster
projection MAE 7.44 over 11 players. One week is noise (rule #5) — it is the
first row of the ledger, not a verdict on the model.
