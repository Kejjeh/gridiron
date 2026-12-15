# What do betting markets predict better than Sleeper? (2026-12-15, reporting only)

Asked by the owner after the DEF/K lines study: what else can game lines and
player props tell us that Sleeper's projection does not? Skill positions
(QB/RB/WR/TE), half-PPR league scoring, Sleeper's projection rescored from its
stat lines (its `pts_half_ppr` uses other QB rules and reads ~2 points high).
40,954 played player-games 2019-2026 wk 14; nflverse closing lines and
kickoff weather; consensus props 2024 wk 4 - 2026 wk 14. Corrections fitted
with the test season held out; intervals resample whole weeks. Pairwise =
same position and week, both Sleeper >= 5. Scripts are throwaway (outside the
repo); the stack-based weight check is `props_blend_backtest.py`.

| finding | effect on pairwise | 95% CI | verdict |
|---|---|---|---|
| props at 0.5 instead of 0.25 (on the stack) | +0.12 pp, MAE lower | [0.02, 0.21], every season | served from wk 16 (PROPS_BLEND_BACKTEST.md) |
| spread + implied total as a correction to Sleeper | +0.01 pp | [-0.03, 0.04], 3/8 seasons | no: Sleeper prices lines for skill players |
| same, QB only | +0.2 pp | [0.06, 0.31], 8/8 | too small to serve |
| + home, dome, wind, cold | +0.05 pp, MAE worse | [-0.01, 0.12] | no |
| wind (kickoff, hindsight) on windy-vs-calm pairs | +0.2 pp | [-0.6, 0.8] | no; Sleeper is ~10-17%/10 mph over 8 high for passers |
| total / spread as a spread-of-outcomes signal | SD ratio 0.91-1.04 | most include 1 | no: shootouts add no upside beyond the mean |

Residual correlations (actual - Sleeper), same game: QB-own WR/TE +0.34
(any total), QB-own RB +0.06, RB-own WR -0.03, QB-opp QB +0.23 (+0.16 at
totals <= 41, +0.30 at >= 48), QB-opp WR/TE +0.10, WR-opp WR +0.05, RB-opp RB
-0.05. QUANT_FOUNDATIONS §2.2's same-team values hold; its estimated
cross-game values (0.30 / 0.20 / 0.15) are 2-3x too high outside shootouts.
Not changed here: the win-probability recipe is an owner decision.

Untestable with free data: line movement (closing lines only), alt lines.
Props taken near kickoff carry about twice the Wednesday gain (PR 51).
