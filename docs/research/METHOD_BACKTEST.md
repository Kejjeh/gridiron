# Do other learners improve the served stack? No. (2026-12-13)

**Short answer: none of linear regression, a decision tree, a random forest,
gradient boosting, k-nearest neighbours or k-means archetypes clears the bar,
overall or at any one position.** Every one loses to the served stack on the
2026 live fold. The owner asked after a boom/bust study
(2026-12-13) compared the same methods; logistic regression predicts a
yes/no and has no points form, so it is not here.

## Method

Command: `PYTHONPATH=src python scripts/research/method_backtest.py --live 2026`
(run in Actions by `.github/workflows/method-backtest.yml`, which restores
Sleeper's past projections).

Each method is fitted per position as a **correction** to the served stack:
target `actual - served`, inputs the shipped advanced columns plus the served
and Sleeper numbers, trained on out-of-fold served numbers (the same inner
folds as the served calibration). Candidate = served + k x correction,
k = 0.5 or 1, through the served calibration line. Hyper-parameters fixed in
advance (see the script). Season-fold CV 2019-2025, weeks >= 4, pairs among
Sleeper >= 5. Bar: better than served on pairwise AND MAE in every fold.

## Results (cross-validated mean, all positions)

| system | start/sit | MAE | folds better: pairwise / MAE |
|---|---|---|---|
| served stack | **64.68%** | 3.862 | |
| Sleeper alone | 64.61% | 3.971 | 1 / 0 |
| linear @0.5 | 64.64% | 3.861 | 3 / 2 |
| decision tree @0.5 | 64.60% | 3.861 | 1 / 3 |
| random forest @0.5 | 64.64% | **3.851** | 2 / 5 |
| gradient boosting @0.5 | 64.59% | 3.854 | 1 / 4 |
| KNN @0.5 | 64.64% | 3.863 | 2 / 3 |
| k-means @0.5 | **64.68%** | 3.869 | 4 / 0 |

Full corrections (k = 1) are worse than half on ordering for every method.
Live 2026 weeks 4-14 (36,196 pairs): served 65.74% / 3.649; every candidate
is lower on both (best: KNN @0.5, 65.70% / 3.658).

By position, nothing passes either. The nearest: QB random forest @0.5
(ordering tied at 63.35%, MAE 5.755 -> 5.702, but 4/7 and 5/7 folds); TE
linear @0.5 (62.17% vs 62.10%, 5/7 folds on ordering, 3/7 on MAE).

## Reading it honestly

- What is left after the stack is mostly noise at this sample size. Trees
  and forests trim point error a little (they shrink extremes) but cost
  ordering, the same pattern as GBM_BACKTEST.md.
- K-means archetypes keep ordering exactly and add error: player type is
  already in the columns.
- Nothing ships. The live shoot-out remains the test for anything new.
