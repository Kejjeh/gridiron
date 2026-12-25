# Career history: does it improve the page's number? (2026-12-06)

**Question (the owner, 2026-12-06).** How much do the projections weigh a player's
career and earlier seasons, and would more long-term data improve accuracy?
Prompted by Josh Jacobs: three 2026 games, the last cut short by an injury
(0.5 points on 4 carries), against 15-17 points a game over 2024-25. The
page had him at 7.6, Sleeper at 11.0.

**Today.** From week 4 the weekly model (`advanced_v1`) reads this season
only: season to date, the last three games, the last game, plus positional
rates. No earlier season, no career rate, no age. Earlier seasons reach the
page only through Sleeper's projection inside the stack. (Week 1-3 priors
were tested separately: `early_season_backtest.py`, WR-10 / QB-12 / TE-13.)

**Candidate blocks** (`scripts/research/career_history_backtest.py`, every
value from data before the week projected): last season's and the last three
seasons' points per game over full games; both faded by games played this
season; age; this season's points per game with injury-shortened games left
out (snap share under half his median).

## First result: the model alone, no Sleeper (cloud run, 2026-12-06)

Season-fold CV 2019-2025, weeks >= 4, pairs within week and position among
players the BASELINE projects at 5+ (Sleeper's past projections could not be
fetched from that machine, so this tests `adv`, not the stack):

| added to `adv` | pairwise (mean) | MAE (mean) | pairwise folds won | MAE folds won |
|---|---|---|---|---|
| nothing | 65.74% | 4.095 | | |
| last season | 65.97% | 4.081 | 7/7 | 6/7 |
| three seasons | 65.98% | 4.079 | 7/7 | 5/7 |
| injury-shortened left out | 65.72% | 4.095 | 2/7 | |
| age | 65.78% | 4.094 | 5/7 | |
| everything | 66.14% | 4.075 | 7/7 | 5/7 |

History helps the model's start/sit order in every season, but MAE is worse
in 2025 (and 2023 for the three-season rate), so no block clears the every-fold bar. Leaving the
injury-shortened game out does nothing on its own: the Jacobs gap is the
missing career rate, not the short game.

## The real test: with Sleeper in the stack (GitHub Actions)

`.github/workflows/career-history.yml` runs the same blocks with Sleeper's
past projections (public, fetched and cached in the run), on the shipped
universe (Sleeper >= 5), adding each block to `adv` and to `stack`. It runs by
hand, on a PR that touches the test, and every Tuesday in season, where the
current season is one more held-out fold through the newest scored week. It
reports in the run summary and an artifact and never writes the model.

**Bar to propose serving a block:** its stack beats the plain stack on
pairwise AND MAE in every fold 2019-2025, and does not lose on the live
season. Serving it is then the owner's decision.

## Result with Sleeper in the stack (Actions run 47593270837, 2026-12-06)

Shipped universe: weeks >= 4, Sleeper >= 5, season-fold CV 2019-2025.

| | pairwise (mean) | MAE (mean) | pairwise folds won |
|---|---|---|---|
| Sleeper alone | 64.61% | 3.970 | |
| stack, plain | 64.53% | 3.995 | |
| stack + last season | 64.54% | 3.994 | 4/7 |
| stack + three seasons | 64.55% | 3.992 | 6/7 |
| stack + everything | 64.62% | 3.993 | 6/7 |
| adv plain / + everything | 63.45% / 63.82% | 4.098 / 4.078 | 7/7 |

Live 2026 (weeks 4-13, 32,777 pairs): stack plain 65.50% / 3.831, stack +
everything 65.37% / 3.826, stack + three seasons 65.51% / 3.826.

**Verdict: no change.** History lifts the model alone by about 0.4 points of
start/sit accuracy, but once Sleeper's projection is in the mix almost all of
it is already there: +0.09 points at best, no block wins every fold, and on
2026 the full block is slightly worse on pairwise. Sleeper's number is where
the career information comes from, and it already carries it. The weekly run
keeps checking as 2026 weeks land; revisit only if a block starts winning the
live season on both metrics.
