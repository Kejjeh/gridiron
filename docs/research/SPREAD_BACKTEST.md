# How wide is one SD of a weekly score?

Asked 2026-12-30 by the owner: recheck every statistical method against the
2026 season. Script: `scripts/research/spread_backtest.py`.

**The fault.** The page's ± was the baseline's mean x a ratio from the
literature (QB .42, RB .55, WR .58, TE .65; floor 1.5). When a better mean
replaced the baseline's (the player model, the Sleeper mix, the props mix), the
± was left as it was, so it belonged to a number the page no longer showed. And
a plain ratio is too narrow for a small projection.

**The change.** ± = a + b x the served projection, floor 1.5:

| position | a | b |
|---|---|---|
| QB | 5.90 | 0.10 |
| RB | 2.34 | 0.39 |
| WR | 2.25 | 0.43 |
| TE | 1.73 | 0.46 |

Fitted by CRPS on 2019-2025, on player-weeks with a box score and a served
projection of 3 or more. Each season of 2019-2025 is graded with a fit on the
other six; 2026 (weeks 4-16) with the fit above. The served mean is the Sleeper
mix, out of sample for the season it is graded on. 2026 is a rebuild from
today's method, not the numbers the page showed each week.

| | 2019-2025, old | new | 2026, old | new |
|---|---|---|---|---|
| player-weeks | 20,843 | | 2,791 | |
| scores inside one SD (a normal score: 68%) | 55.9% | 69.3% | 54.8% | 70.7% |
| CRPS (lower is better) | 3.467 | 3.388 | 3.360 | 3.289 |

CRPS is lower in all 7 held-out seasons and in 2026. QB, RB, WR and TE all move
from 53-66% inside to 68-74%.

**What it does to the decisions.** In random lineups dealt from each week's top
players, log loss of the closed-form win chance goes from .6644 to .6641
(95% interval of the change -.0007 to -.0001) on 2019-2025, and from .6505 to
.6502 on 2026, which is noise. The error of the margin in SDs stays near 1
(1.02 and 0.97), inside the 0.9-1.1 that `docs/research/PWIN_CALIBRATION.md`
asks of the raw formula. That study was rerun whole with the new ± (full
lineups with kickers and defenses, and this league's 157 real matchups): the raw
formula still passes its rule, so the win formula is not changed. Fewer swaps clear
the "within noise" line, and those that do are right slightly more often: 73.5%
to 75.1% on 2019-2025, 73.9% to 76.3% on 2026.

Not graded by the script: means mixed half and half with player props. The
review of this change measured them: 69% inside one SD in each of 2024, 2025 and
2026, against 60-62% before.

**Limits.**

- Under 3 projected points the new ± is too wide: 85% of scores fall inside
  (60% did before). Nobody starts these players.
- The error is treated as symmetric. Real scores are skewed to the right.
- Players without a box score that week are not in the grade.
- Kickers keep the literature's ratio (65% inside on 2019-2025, 62% on 2026) and
  defenses their model's own error.
- The rows need Sleeper's past projections, so they are not in this repository.
