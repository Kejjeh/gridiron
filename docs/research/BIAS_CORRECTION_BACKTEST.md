# Should a player's record against his projection correct it? No. (2026-12-13)

**Short answer: no correction built from a player's own miss this season
clears the bar, overall or at any position, against Sleeper or against the
served stack.** Players who have missed their projection all season mostly
stop missing: the pattern is regression to the mean, not a lasting bias.
Nothing ships. The record is still shown beside projections in nfl-gamezone
(context, not a correction), so a close call is made knowingly.

## The question

Week 14 of 2026: a TE Sleeper projected 7.2 was started over a free agent
projected 5.3. He had scored 5.1 a game against 6.9 projected (beat it 4 of
11); he scored 2.7, the free agent 17. The owner: "Do not let this happen
ever again." Would correcting each projection by the player's record have
helped, out of sample?

## Method

Command: `PYTHONPATH=src python scripts/research/bias_correction_backtest.py --live 2026`
(run in Actions by `.github/workflows/bias-correction.yml`, which restores
Sleeper's past projections).

- **Correction**: the player's mean miss (actual minus projection) over his
  games so far this season, weeks before the one predicted, shrunk by
  empirical Bayes `n / (n + k)`. k = within-player variance / between-player
  variance of the miss, per position, method of moments on the training
  seasons only. No game yet: no correction.
- **Candidates, fixed in advance**: served + the shrunk miss vs Sleeper
  (x0.5, x1); served + the shrunk miss vs the served stack itself (x0.5, x1);
  served + the unshrunk miss after 3 games ("he's averaging 1.8 under");
  Sleeper + its own shrunk miss, judged against Sleeper alone.
- **Bar** (as everywhere here): season-fold CV 2019-2025, weeks >= 4, pairs
  within week and position among Sleeper >= 5; better on pairwise AND MAE in
  every fold. 2026 weeks 4-14 reported as a live fold, not part of the bar.
- The props blend (served from week 15) has history only from 2024, so the
  reference is the stack, the blend's own base.

## Results (cross-validated mean, all positions)

| system | start/sit | MAE | folds better: pairwise / MAE |
|---|---|---|---|
| served stack | **64.68%** | 3.862 | |
| served + miss vs Sleeper @0.5 | 64.67% | 3.858 | 3 / 6 |
| served + miss vs Sleeper @1 | 64.61% | 3.857 | 2 / 4 |
| served + miss vs stack @0.5 | **64.68%** | 3.858 | 3 / 5 |
| served + miss vs stack @1 | 64.64% | **3.856** | 3 / 5 |
| served + unshrunk miss | 61.60% | 4.093 | 0 / 0 |
| Sleeper alone | 64.61% | 3.971 | |
| Sleeper + its shrunk miss | 64.53% | 3.962 | 2 / 5 (vs Sleeper) |

Live 2026 weeks 4-14 (38,001 pairs): served 65.58% / 3.662; every candidate
is lower on ordering (best: miss vs stack @0.5, 65.56% / 3.663). Sleeper +
its shrunk miss: 65.28% / 3.746 against Sleeper's 65.44% / 3.737.

By position nothing passes either. The nearest is QB: the miss vs Sleeper
@0.5 cuts MAE 5.755 -> 5.712 (6/7 folds) but orders worse (63.30% vs 63.35%,
4/7). At TE every candidate is worse on ordering.

**The unshrunk miss is the trap.** Reading "he's averaging 1.8 under" at face
value costs three points of start/sit accuracy (64.68% -> 61.60%) and every
fold. That is the week-14 reasoning turned into a rule.

## How much is a lasting player bias?

The fitted shrinkage (2026 live fit, games of evidence needed for half
weight): QB ~10, RB ~105, WR ~340, TE none at all (no measurable stable
per-player miss). Against the served stack: QB ~17, RB ~70, WR ~84, TE ~630.
An eleven-game TE record carries essentially nothing.

## What flagged players did next

The nfl-gamezone chronic rule: >= 4 games, mean miss >= 1.5 a game either
way, beat share under 40% (below) or over 60% (above).

| season | flagged below: past miss -> next week | next beat | flagged above: past -> next | next beat |
|---|---|---|---|---|
| 2019 | -2.93 -> +0.11 | 41% | +4.75 -> +2.61 | 63% |
| 2020 | -2.86 -> +0.20 | 46% | +3.91 -> +0.66 | 45% |
| 2021 | -3.15 -> -1.24 | 36% | +4.65 -> +1.03 | 44% |
| 2022 | -2.77 -> +0.20 | 42% | +3.24 -> -0.25 | 43% |
| 2023 | -2.57 -> -0.04 | 42% | +3.52 -> +0.48 | 48% |
| 2024 | -2.66 -> +0.06 | 38% | +3.41 -> +0.66 | 50% |
| 2025 | -2.77 -> -0.44 | 39% | +3.28 -> -0.42 | 43% |
| 2026 live | -2.87 -> +0.58 | 47% | +3.46 -> -0.48 | 41% |

Averaged over 2019-2025: flagged below missed by 2.8 a game and then by 0.2;
flagged above beat it by 3.8 and then by 0.7. Against the served stack the
flagged-below players actually scored 0.1-1.4 ABOVE it (about +1.0 on average) the next week: the
stack already discounts them, if anything too much.

## Reading it honestly

- The week-14 loss was mostly variance. A 1.9-point edge at TE is close to a
  coin flip (TE pairwise ~62% across all pairs, lower for close ones), and the
  free agent's 17 was not predictable from either record.
- What would have helped is process, not a correction: compare every viable
  free agent at the slot (not two), and read gridiron's served board (now
  with the props blend), which already beats Sleeper on both measures.
- Nothing ships. Do not re-propose a per-player bias correction without a new
  input (e.g. a role change the projection has not caught).
