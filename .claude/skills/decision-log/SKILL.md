---
name: decision-log
description: Grade a finished week's Gridiron advice against actual points and keep a season-long accuracy ledger — which archived board to grade, actual points from nflverse, the owner's confirmed moves, and the season-to-date hit rates. Use after a week's games are final (Tuesday onward), or when the owner asks whether the advice has been any good.
---

# decision-log

Rule #7: grade the choice with the rejected side, from numbers frozen at
decision time. `gridiron.decisions.grade_archive` does the grading; this
skill runs it every week so accuracy accumulates.

## Steps

0. The cloud build now grades every week by itself once its last game is
   final (`grade_week.py --finished`, `gridiron.grading`): it pins the last
   board built before the Sunday slate, grades it from the cached box
   scores, and the board's **Report card** section shows the result. That
   grade records no owner decisions, and the build commits it to
   `data/ledger/grades/season<YYYY>.csv` (job `save_grades`; it adds missing
   weeks only and never changes a committed one). Run the steps below when
   the owner wants their actual moves on record. `git pull` first, so the
   commit carries both.

1. Archives: `PYTHONPATH=src python scripts/weekly/fetch_record.py` prints an
   `archives:` path (the decision-time records the cloud carries). Locally
   they are under `data/ledger/decisions/`.
2. Ask the owner which moves they actually made that week (adds, drops,
   swaps), unless they already said. Only those become `--acted` keys; the
   program never infers what the owner did.
3. Grade the board as it stood before the Sunday early kickoff (13:00 ET =
   17:00 UTC during EDT, 18:00 UTC after the November clock change):

       PYTHONPATH=src python scripts/weekly/grade_week.py --week <W> \
           --archives <archives path> --before <Sunday kickoff, UTC ISO> \
           --actuals-nflverse [--acted <key> ...] [--declined <key> ...]

   Keys are printed in the table (`start_sit:FLEX:<held>:<alternative>`,
   `waiver:<slot>:<drop>:<add>`). Without network, use `--actuals-cache
   data/research/cache/season<YYYY>` or `--actuals-record <later record>`
   (the latter misses adds another manager has since claimed).
4. Report: the week's summary line, the projection-direction rate, the
   roster projection MAE, and the season-to-date line. Name the biggest
   misses from the table (a large projected edge that went the other way).
5. Commit `data/ledger/grades/season<YYYY>.csv` — aggregate counts only, no
   names or ids — with the week's result in the message.

## Reading the numbers

- `agree/scorable` counts only advice the page ENDORSED (gate open, add not
  UNVERIFIED). It is often empty: on game days the page withholds.
- `direction_agree/direction_n` is the projection's directional hit rate,
  advice or not — the model's report card. Since #28 (owner, 2026-11-18) it
  counts ONE comparison per lineup slot a week (the top waiver add, or the
  closest start/sit), and it is split into `ss_direction_*` (start/sit) and
  `wv_direction_*` (waiver: the add against the starter he would displace,
  signed by the board's `lineup_gain`, never against the drop). Report the
  two apart. A row with blank split columns was graded before #28: its
  direction is pooled (every pair, waivers against the drop) and is not
  comparable. `--acted` waiver keys still name the drop:
  `waiver:<slot>:<drop>:<add>`.
  A waiver add whose displaced starter has no stat line is graded against 0
  when the board projected that starter at exactly 0 (week 11: Ward over an
  out Maye), and is ungradeable when it gave him a real projection
  (owner decision 2026-12-25, #39 option B).
- The **shoot-out** line compares this repo's projection, Sleeper's
  pre-kickoff projection and their average on the same players; report the
  week and the season-to-date line — it decides which projection the page
  should use (docs/research/PROJECTION_BACKTEST_2025.md).
- A single week is noise. Do not retune anything from one week's grade;
  a model change needs an out-of-sample win over the full baseline (rule #5).

## Never

- Never submit anything to the league, and never record an `--acted` key
  the owner did not confirm.
- Never grade from the archive's own projections as if they were actuals,
  and never re-project a past week.
- Never commit per-player grade tables (stdout only).
