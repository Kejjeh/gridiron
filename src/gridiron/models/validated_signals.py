"""Rule #5, as an import-time assert rather than a habit.

No model feature ships without beating a baseline that contains ALL existing
features, out-of-sample. This module is the registry that gate reads:

  * `BASELINE` names the one projection that everything is measured against.
    It is the ARCHITECTURE step-3 shape — usage prior × positional efficiency
    × line multiplier (docs/research/QUANT_FOUNDATIONS.md §1.4) — and it is
    labelled a BASELINE, never a validated model, everywhere it is rendered.
  * `FEATS` is the list of signals a projection may use ON TOP of the
    baseline. It is empty. Adding a name here without a matching entry in
    `VALIDATED` fails every import of `gridiron.projection`, which is what
    smoke.py runs first.
  * `VALIDATED` maps a feature name to the out-of-sample evidence that it
    beat the full baseline: the chronological evaluation's file, the weeks
    it covered and the metric delta. `gridiron.evaluate` is the tool that
    produces that evidence; a feature is not validated because someone
    believes in it.

The plv_clone scar (rh3/rp3-v2): a candidate signal evaluated against a
stripped-down baseline over-claimed its lift four-fold. The gate exists so
that the comparison is always against everything already in.
"""
from __future__ import annotations

BASELINE = "usage_prior x positional_efficiency x line_multiplier"

#: Signals layered on the baseline.
FEATS: tuple[str, ...] = ("advanced_v1", "advanced_v1_k", "advanced_v1_def", "ros_v1",
                          "role_change_v1", "stack_v1", "props_blend_v1")

#: feature name -> {"evidence": path, "weeks": (lo, hi), "mae_delta": float}
VALIDATED: dict[str, dict] = {
    # gridiron.models.advanced: the full baseline as an input plus expected
    # (Coefficients refit on 2019-2025 since 2026-10-01 — six training
    # seasons beat two on both metrics in every held-out season,
    # docs/research/FEATURE_EXPANSION.md; the evidence below is the original
    # out-of-sample test of the feature set.)
    # fantasy points, snap/target/air-yards share, NGS, opponent, vacated
    # opportunity and depth-chart rank. Trained 2023-2024, scored on 2025
    # weeks 4-18 (4,798 player-weeks, 60,813 start/sit pairs): start/sit
    # 64.0% vs the baseline's 63.1%, better in 13 of 15 weeks.
    "advanced_v1": {
        "evidence": "docs/research/ADVANCED_STATS_BACKTEST_2025.md",
        "script": "scripts/research/advanced_model_backtest.py",
        "season": 2025, "weeks": (4, 18),
        "mae_delta": -0.074, "pairwise_delta": 0.0088,
    },
    # Kickers: the baseline kicker projection as an input plus the kicker's
    # own points per game, his team's FG/PAT attempts per game, implied
    # total, spread and dome. 2025 weeks 4-18 (427 kicker-weeks, 5,526
    # pairs): start/sit 56.8% vs the baseline's 53.6%, better in 11 of 15.
    "advanced_v1_k": {
        "evidence": "docs/research/K_DEF_BACKTEST_2025.md",
        "script": "scripts/research/k_def_backtest.py",
        "season": 2025, "weeks": (4, 18),
        "mae_delta": -0.097, "pairwise_delta": 0.0323,
    },
    # Team defenses had NO projection (the board abstained), so the full
    # baseline is the defense's own points per game. Pressure, takeaways,
    # points allowed, the opponent's implied total, sacks allowed and
    # giveaways. 2025 weeks 4-18 (448 team-weeks, 6,138 pairs): start/sit
    # 61.5% vs 54.0%, better in 13 of 15 weeks.
    "advanced_v1_def": {
        "evidence": "docs/research/K_DEF_BACKTEST_2025.md",
        "script": "scripts/research/k_def_backtest.py",
        "season": 2025, "weeks": (4, 18),
        "mae_delta": -0.344, "pairwise_delta": 0.0751,
    },
    # Rest-of-season rankings (gridiron.ros): per position, the method that
    # ordered players best in season-fold cross-validation over 2019-2025
    # (cuts at weeks 4-14, through week 17) — advanced_v1 rates, schedule-
    # nudged or combined; points per game so far was weakest everywhere.
    # Spearman gain over ppg: QB +.073, RB +.045, WR +.058, TE +.092,
    # K +.064, DEF +.095; pairwise +1.8 to +4.1 points.
    "ros_v1": {
        "evidence": "docs/research/ROS_BACKTEST.md",
        "script": "scripts/research/ros_backtest.py",
        "season": (2019, 2025), "weeks": (4, 14),
        "mae_delta": None, "pairwise_delta": 0.030,
    },
    # The role-change block inside advanced_v1 (gridiron.models.advanced
    # ROLE_FEATURES): the player's LAST game — expected points,
    # opportunities, snap share — beside the trailing averages, so a backup
    # who carried the team's last game is priced on it the next week.
    # Season-fold CV 2023-2025, weeks 4-18 (14,115 player-weeks, 178,947
    # pairs), against the shipped set (all existing features): start/sit
    # 63.72% vs 63.62%, MAE 3.983 vs 3.997, better on BOTH in every fold.
    # Tested and not shipped: team-share and jump features, teammates
    # missing from the box score, teammates on a reserve list (the depth
    # chart already carries that), exponential averages (a tie with +last).
    "role_change_v1": {
        "evidence": "docs/research/ROLE_CHANGE_BACKTEST.md",
        "script": "scripts/research/role_change_backtest.py",
        "season": (2023, 2025), "weeks": (4, 18),
        "mae_delta": -0.014, "pairwise_delta": 0.0010,
    },
    # What the page SERVES for a skill player whose pre-kickoff Sleeper
    # number is in: the mix of advanced_v1 and that number, on the MEAN
    # scale (gridiron.models.advanced STACK_NAME, `stack_form`, pushed back
    # through its median line so it sums and compares with every other
    # number on the page). The full baseline here is advanced_v1 itself,
    # every existing feature included. Season-fold CV 2019-2025, weeks 4-18
    # (421,457 pairs): start/sit 64.68% vs 63.45%, MAE 3.977 vs 4.098,
    # better on BOTH in every held-out season, ordering better at every
    # position in every season and in the 5-10 Sleeper band the owner's
    # decisions live in. Two live weeks of 2026 had
    # the page below its own baseline on the owner's decision set; the
    # offline harness reproduced them and found no pipeline defect, and
    # gating or shrinking the advanced layer by position or tier was
    # refuted out of sample (docs/research/STACK_SERVING.md).
    "stack_v1": {
        "evidence": "docs/research/STACK_SERVING.md",
        "script": "scripts/research/stack_vs_page.py",
        "season": (2019, 2025), "weeks": (4, 18),
        "mae_delta": -0.122, "pairwise_delta": 0.0123,
    },
    # gridiron.propsfeed: 0.75 x the served stack (mean scale) + 0.25 x a
    # consensus player-props projection, where props cover the player. Held
    # out by season, weight fixed before the test: better than the served
    # mean-scale stack on start/sit AND MAE in 2024 (wk 4-18), 2025 and 2026
    # (wk 4-13), 157,222 pairs among Sleeper >= 5. Served from the week-15
    # board by owner decision 2026-12-13 (docs/DECISIONS.md).
    "props_blend_v1": {
        "evidence": "docs/research/PROPS_BLEND_BACKTEST.md",
        "script": "scripts/research/props_blend_backtest.py",
        "season": (2024, 2026), "weeks": (4, 18),
        # 0.5 on props from the week-16 board (2026-12-15 rerun through 2026 wk 14,
        # stack on its median line: 65.55% vs 65.14%, MAE 5.112 vs 5.156)
        "mae_delta": -0.044, "pairwise_delta": 0.0042,
    },
}

_unvalidated = [f for f in FEATS if f not in VALIDATED]
assert not _unvalidated, (
    f"rule #5: feature(s) {_unvalidated} are in FEATS without out-of-sample "
    f"evidence in VALIDATED. Run the chronological evaluation "
    f"(gridiron.evaluate) against the full baseline first."
)
