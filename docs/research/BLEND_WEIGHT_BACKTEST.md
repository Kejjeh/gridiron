# Should the stack lean further toward Sleeper?

Asked 2026-12-06 by the owner, after the weekly ledger showed Sleeper alone
ordering start/sit slightly better than the served stack through week 11 of
2026 (59.2% against 58.4%; the stack had the smaller error).

Test: `scripts/research/blend_weight_backtest.py`, run in GitHub Actions
(`.github/workflows/blend-weight.yml`, run 47595839004), because it needs
Sleeper's past projections. Season-fold CV 2019-2025, weeks >= 4, pairs within
week and position among Sleeper >= 5, plus 2026 weeks 4-13 as a held-out live
fold. `wK` = (1 - K) x the served mix + K x Sleeper; `shrinkK` = the served form
with the residual shrink at K instead of 0.5. All calibrated out of fold.

| system | pairwise (CV mean) | MAE (CV mean) | beats served, both metrics, every fold | 2026 pairwise | 2026 MAE |
|---|---|---|---|---|---|
| served stack (w0) | 64.68% | 3.862 | - | 65.67% | 3.650 |
| w0.1 | 64.68% | 3.864 | no (3/7, 2/7) | 65.63% | 3.649 |
| w0.25 | 64.68% | 3.867 | no (4/7, 0/7) | 65.65% | 3.649 |
| w0.5 | 64.66% | 3.874 | no (2/7, 0/7) | 65.54% | 3.650 |
| w1 (Sleeper, calibrated) | 64.61% | 3.890 | no (1/7, 0/7) | 65.54% | 3.659 |
| shrink0 | 64.68% | 3.861 | no (5/7, 5/7) | 65.66% | 3.647 |
| shrink0.25 | 64.69% | 3.861 | no (4/7, 6/7) | 65.66% | 3.648 |
| Sleeper raw | 64.61% | 3.971 | no (1/7, 0/7) | 65.54% | 3.731 |

**Verdict: no change.** Every step toward Sleeper makes the error worse in
nearly every fold and does not order better; on 2026 itself, over every
projected player, the served stack orders better than Sleeper (65.67% against
65.54%) with a smaller error. A smaller shrink is a tie (differences under 0.01
points of pairwise) and clears the bar in no fold set. The ledger's 59.2/58.4
gap is on the board's own shoot-out set, about 2,200 pairs over weeks 4-11
against 32,777 here, where 0.8 points is within noise (Sleeper won 5 of 8
weeks). Re-run by hand (workflow_dispatch) if the ledger gap grows.
