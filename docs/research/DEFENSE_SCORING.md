# A defense's points allowed, the way Sleeper counts it

Found 2026-12-30. The owner asked for the fix.

**The fault.** `scoring.defense_points` got the opponent's final score as points
allowed. Sleeper leaves out what the opponent's own defense scored.

**The rule now** (`scoring.points_allowed`): the opponent's score, less 6 for each
touchdown and 2 for each safety by the opponent's defense. The kick after such a
touchdown still counts, and so do kick and punt return touchdowns. Taking return
touchdowns off as well matches fewer games in every season from 2020 on.

nflverse's `fumble_recovery_tds` also holds an offense falling on its own fumble
in the end zone. It now counts as a defensive touchdown only as far as the team
recovered an opponent's fumble. That corrects seven team-weeks of 2020-2024, both
in points allowed and in the defense's own 6 points, and makes none worse.

**Against Sleeper's own numbers.** Points use this league's weights on Sleeper's
stat lines. On the 792 defenses rostered in this league in 2023-2026, that gives
exactly the points the league awarded.

| season | team-weeks | points allowed equal, before | after | league points equal, before | after | average gap, before | after |
|---|---|---|---|---|---|---|---|
| 2020 | 512 | 86.7% | 99.2% | 83.6% | 89.5% | 0.24 | 0.13 |
| 2021 | 544 | 88.6% | 99.8% | 82.7% | 89.3% | 0.25 | 0.14 |
| 2022 | 542 | 86.9% | 99.6% | 83.8% | 90.0% | 0.27 | 0.13 |
| 2023 | 544 | 86.6% | 100% | 84.0% | 90.4% | 0.24 | 0.10 |
| 2024 | 544 | 89.7% | 99.6% | 85.7% | 91.0% | 0.22 | 0.12 |
| 2025 | 544 | 90.3% | 99.6% | 86.6% | 91.2% | 0.20 | 0.12 |
| 2026, weeks 1-16 | 480 | 445 | 479 | 417 | 427 | 0.18 | 0.13 |

In 2026 the fix changes 19 defenses' points, by 1 or 3. The points that still
differ are mostly special-teams fumbles, which nflverse does not separate out
(`scoring.DEFENSE_UNSCORED`). The one points-allowed miss of 2026 is week 8,
Arizona against Dallas: Dallas's offense scored on its own fumble and its defense
recovered another, and the team line cannot tell them apart. 2019 improves less
(points allowed equal on 88% before, 94% after).

**The defense projection.** Its inputs include past points and points allowed, so
it moves a little: 0.11 points at most over 2026, and 0.06 for week 17. No defense
moved more than one place in week 17's order. The shipped weights are kept. Graded on
Sleeper's points, weeks 4 on, with the scored season left out of the fit:

| | start/sit, 2019-2025 | average miss | start/sit, 2026 | average miss |
|---|---|---|---|---|
| before | 61.01% | 4.663 | 62.16% | 4.092 |
| corrected inputs, same fit | 61.00% | 4.662 | 62.22% | 4.091 |
| corrected inputs, refitted | 60.91% | 4.683 | 62.02% | 4.114 |

**Check.** `tests/test_k_def.py` scores all 480 team-weeks of 2026 weeks 1-16 from
`tests/fixtures/defense_2026_weeks_1_16.csv` (public team stats, no league data)
and compares them with Sleeper's. `scripts/research/defense_scoring_reconcile.py`
does the same for any season from the live sources.

**Missing data.** With a final score but no stat line for the opponent, points
allowed and the defense's points are both unknown. No game of 2019-2026 has that gap.

**Not changed.** Weeks already graded keep the grades they were given.
