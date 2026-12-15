# Does a props-derived projection improve the served stack? Yes, it clears the bar. (2026-12-13)

**Short answer: blending a player-props projection into the served stack beats
the served stack on start/sit ordering AND error in every season tested
(2024, 2025, 2026 live), at every weight tried.** The props projection on its
own ties Sleeper and the stack in 2026 and wins in 2024-25; the gain comes from
combining them. Served from the week-15 board by owner decision (see the end).

## What was tested

The owner asked how gridiron compares to a free site whose weekly
projections are medians built from consensus player props: anytime-TD price
(Poisson rate x 6), yardage lines (a log-normal median from the line and its
price), and receptions, pass TDs and interceptions (the Poisson rate implied by
the over price). Its numbers were rebuilt privately for 2024 week 4 to 2026
week 13 from its public odds snapshots (matched the site to the cent on the
weeks checked), rescored to this league (interceptions -1) and joined to
nflverse on a FantasyPros -> gsis id crosswalk (6,527 of 6,533 player-weeks).
**The numbers are not in this repository** (no licence to republish them);
`scripts/research/props_blend_backtest.py --props-csv PATH --live 2026` reruns
the test on any props CSV of the same shape, gridiron's own `market_v1` included.

The served stack is rebuilt exactly as in BLEND_WEIGHT_BACKTEST.md, out of
fold for each test season. Candidates fixed in advance, nothing fitted on test
data: `b<w>` = (1 - w) x served + w x props where props exist, else served.
Weeks >= 4, pairs within season, week and position among Sleeper >= 5.
Bar: better than served on pairwise AND MAE in every season.

## Results

All player-weeks (6,671 rows, 157,222 pairs; props cover 78% of rows):

| system | start/sit | MAE | 2024 pw / MAE | 2025 pw / MAE | 2026 pw / MAE | weeks better (pw / MAE, of 41) | pw gain, 95% CI over weeks |
|---|---|---|---|---|---|---|---|
| served stack | 65.12% | 5.148 | 64.49 / 5.263 | 65.43 / 5.095 | 65.64 / 5.058 | | |
| b0.1 | 65.25% | 5.135 | 64.60 / 5.238 | 65.60 / 5.088 | 65.76 / 5.050 | 31 / 35 | +0.13 pp [0.08, 0.18] |
| b0.25 | 65.42% | 5.119 | 64.73 / 5.209 | 65.86 / 5.082 | 65.83 / 5.042 | 28 / 34 | +0.30 pp [0.19, 0.41] |
| b0.5 | **65.54%** | **5.106** | 64.86 / 5.179 | 66.01 / 5.079 | 65.88 / 5.036 | 27 / 30 | +0.41 pp [0.23, 0.59] |

Only the rows props cover (5,211 rows, 103,701 pairs), the systems alone:

| system | start/sit | MAE | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|
| served stack | 62.87% | 5.379 | 61.94 | 63.06 | 63.72 |
| Sleeper | 62.84% | 5.424 | 61.92 | 63.01 | 63.73 |
| props alone | 63.40% | 5.349 | 62.42 | 63.92 | 63.83 |
| b0.25 | 63.25% | 5.342 | 62.26 | 63.60 | 63.93 |

For scale: the stack's edge over Sleeper alone is about 0.1 point of pairwise;
b0.25 adds 0.3.

## Caveats

- **Timing.** The props are the last pre-kickoff consensus (snapshots every ~3
  hours; post-game lines were checked and are no closer to the result than the
  Wednesday ones, so nothing leaks). On Wednesday's snapshot alone, props cover
  fewer players (2,191 rows) and the blend's gain halves (+0.14 pp pairwise,
  MAE better in 2024 and 2026, worse in 2025). The gain needs props taken close
  to kickoff, which the board's game-day rebuilds can use.
- Weights were chosen before the run and not tuned; 0.5 did best of the three,
  so w should be fixed in advance (0.25 is the conservative choice).
- 2024 covers weeks 4-18 only; three seasons is a small set of folds.

## On the number the page serves (mean scale)

The page serves the stack on the MEAN scale (STACK_SERVING.md), not through
its median line. The same 0.25 blend on that number, same rows:

| system | start/sit | MAE | 2024 pw / MAE | 2025 pw / MAE | 2026 pw / MAE | weeks better (pw, of 41) |
|---|---|---|---|---|---|---|
| served stack (mean scale) | 65.12% | 5.219 | 64.49 / 5.220 | 65.43 / 5.263 | 65.64 / 5.149 | |
| 0.75 x stack + 0.25 x props | **65.36%** | **5.197** | 64.67 / 5.206 | 65.77 / 5.236 | 65.82 / 5.123 | 29 |

Better on both measures in every season.

## Decision (owner, 2026-12-13)

Served from the week-15 board as `props_blend_v1` (`gridiron.propsfeed`),
lifting the week-14 freeze for this change and making one named exception to
"sanctioned APIs only": see docs/DECISIONS.md. The props are read at build
time from public snapshot files and never committed; a missing or stale feed
means the stack alone.

## Weight revisited (2026-12-15): 0.5, from the week-16 board

The 2026-12-13 run named 0.25 the conservative pick although 0.5 did best of
the three weights fixed in advance. Rerun through 2026 week 14 (6,817 rows,
160,705 pairs), with 0.75 added and each weight graded against the 0.25 now
served (`all_rows_vs_b0.25` in the JSON):

| props weight | start/sit | MAE | 2024 pw / MAE | 2025 pw / MAE | 2026 pw / MAE | vs 0.25: pw gain, 95% CI over 41 weeks | every season both |
|---|---|---|---|---|---|---|---|
| 0 (stack) | 65.14% | 5.156 | 64.49 / 5.263 | 65.43 / 5.095 | 65.66 / 5.096 | | |
| 0.25 | 65.44% | 5.126 | 64.73 / 5.209 | 65.86 / 5.082 | 65.86 / 5.076 | | |
| **0.5** | **65.55%** | **5.112** | 64.86 / 5.179 | 66.01 / 5.079 | 65.91 / 5.065 | +0.12 pp [0.02, 0.21], 26/41 weeks | **yes** |
| 0.75 | 65.65% | 5.112 | 64.96 / 5.172 | 66.16 / 5.086 | 65.92 / 5.064 | +0.21 pp [0.05, 0.36] | no (MAE 2025) |

0.5 beats 0.25 on start/sit AND MAE in every season; 0.75 orders better but
loses on error in 2025, so it fails the bar. A separate check against Sleeper
alone (the props number replacing Sleeper's stat line by stat line, weights
fitted with each season held out) puts the best weight at 0.5-1.0: about
0.9-1.0 for QBs, 0.7-1.0 for WRs, 0.5-0.7 for RBs and TEs, and the move from
0.25 to 0.5 helps WR and RB orderings and leaves QB and TE level. By stat,
props order touchdowns far better than Sleeper (WR anytime TD +3.3 pp of
pairwise, QB pass TDs +2.7, QB rush yards +1.7; intervals exclude 0) and
receiving yards no better. Blending stat by stat is no better than blending
the points. Survey: MARKET_EDGES_2026.md.
