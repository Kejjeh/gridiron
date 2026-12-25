# gridiron — fantasy football decision engine

Keep this file tight. The ceiling is enforced by `tests/test_claude_md_budget.py`
(two-sided ratchet). Detail goes in `docs/memory/` with a one-line headline here.

## Orientation
- Seed doc: `docs/BOOTSTRAP_FROM_PLV.md` — the plv_clone lessons this repo is
  built on. Read it before proposing architecture.
- Current state and next step: `HANDOFF.md`. Decisions: `docs/DECISIONS.md`,
  ADRs in `docs/adr/`. Principles: `docs/PRODUCT.md`, `docs/DESIGN.md`, `docs/SECURITY.md`.
- `src/gridiron/` is the production boundary; scripts import from it, never
  the reverse. `paths.py` is the ONLY place the repo root is computed.
- Verified math + constants: `docs/research/QUANT_FOUNDATIONS.md`. Read §1.4
  (Vegas moves efficiency, not volume) before touching projections.

## Commands
- After ANY change: `python scripts/ci/smoke.py` (offline, <60s), then `python scripts/ci/verify.py` (offline, ~5 s: the real commands, both pages and the grade on an invented week; expect `VERIFY PASSED`; docs/memory/verify.md).
- Full suite: `python scripts/ci/run_summary.py -- python -m pytest`
  (never run bare pytest into agent context — the summary wrapper exists so
  output doesn't flood the window).
- Behavior-preserving refactors: `python scripts/ci/golden_run.py` A/B.
- Weekly (in-season): `PYTHONPATH=src python scripts/ingest/pull_week.py` then
  `PYTHONPATH=src python scripts/weekly/report.py --write`. Report reads the
  cache only — offline, and it states every input's as-of week and staleness.
- Decision board (offline): `PYTHONPATH=src python scripts/weekly/dashboard.py
  --write`; scenarios + phone-fit check: `scripts/weekly/dashboard_scenarios.py
  --screenshot`. Freshness GATES actions (`gridiron.gating`), locks are
  three-valued, absence is NEVER a bye unless the schedule declares one or
  proves it by count (`lineup.proven_byes`: whole season present), and the
  board is built in the cloud every 15 min (best effort, never real time)
  with its records AND last-good inputs carried between runs by
  `gridiron.carryover` (an Actions cache, not durable storage). The repo and
  the personalised pages are PUBLIC by owner decision (2026-09-21):
  `gridiron.publication` packages two allowlisted HTML files (+ app icons, + the
  `gamezone.json` feed) under the `GRIDIRON_PUBLIC_PUBLICATION` opt-in — never a
  record, cache or archive — and artifacts, caches and logs are public. A pickup
  is a move ONLY if it improves THIS WEEK's lineup (`gridiron.waivers`); an
  acquisition is CONDITIONAL; the Free Agent Radar verdicts every projected
  pool player. Game Day (`scripts/weekly/gameday.py`): platform actuals only,
  archived moves re-judged NOW by id, one-tap read-only refresh. Full board
  and Game Day invariants: docs/memory/board.md.
- Weekly routine (skills in `.claude/skills/`: roster-audit, waiver-board,
  start-sit, decision-log): `scripts/weekly/fetch_record.py` ->
  `weekly_review.py` (usage trends, ROS, `--ranks`, `--watch`), and after the
  week `grade_week.py`. ROS tables: `ros_rankings.py`. Detail: weekly_routine.md.
- Settings drift check: `PYTHONPATH=src python scripts/verify_league_settings.py`.

## Rules (full text in docs/memory/rules.md — cite by number)
1. League settings are VERIFIED (2026-09-08, re-verified 2026-09-17: 55/55
   constants, `scripts/verify_league_settings.py`). Engines still gate on
   `SETTINGS_VERIFIED`; never flip a flag to unblock a run.
2. Scoring has ONE implementation: `gridiron.scoring.fantasy_points`. Never
   copy a weight into a script.
3. Every join anchors on a stable player id (nflverse `gsis_id`/`player_id`;
   platform ids via ONE cached crosswalk). Never name-match, never `.str.contains`.
4. Derive role from usage (snap/route/target share), never from the roster
   position tag.
5. No model feature ships without beating a baseline that contains ALL
   existing features, out-of-sample — enforced by import-time assert once
   models exist.
6. Opportunity (volume) is modeled explicitly and fast; efficiency is a
   slow-moving prior. In-season usage deltas are real; efficiency deltas are noise.
7. Decisions are denominated in ΔP(win), not projected points. Log every
   decision WITH the rejected side; grade the choice, not the projection.
8. Alerts fire on TRANSITIONS only; freshness checks are cadence-aware
   (the week has a shape: Wed waivers, Fri designations, Sun inactives).
9. Credentials live in `.env` (gitignored) only, prefix `GRIDIRON_`, read via
   `gridiron.config`. Never write a credential into a tracked file.
10. Don't commit bulk data (`data/research/cache/` ignored) or roster-bearing
    weekly reports (`data/outputs/week*_report.*` ignored — they name the
    owner's players); DO commit the small projection/ledger CSVs.
11. "Questionable" ≠ out; "on roster" ≠ startable; "in IR slot" ≠ IR-eligible
    (it locks the whole Sleeper lineup: ADR-0002). No wrong-call accessors.
12. Skills only from rule 12's allowlist (rules.md; enforced by
    tests/test_skill_registry.py). Resist premature skill growth.

## Skills for this repo

Load these with the Skill tool when the situation comes up; the user does not need to ask.

| Situation in this repo | Skill |
|---|---|
| How the team looks; who is gaining or losing work | `roster-audit` |
| "Suggest moves"; who to add or drop (every add/drop goes through `scripts/weekly/move_check.py`) | `move-plan`; screenshots or named free agents: `waiver-board` |
| Who to start or bench this week; a specific slot | `start-sit` |
| Games in progress or just ended; "any FA going off?"; look again after the late games | `live-check`; once final, grading: `decision-log` |
| A board number, bye, lock or freshness verdict looks wrong; the cloud build failed | `diagnosing-bugs`; "how did we miss X?": `miss-postmortem` |
| Writing ingest/projection/board code where absence, staleness or a name-match could pass as a real answer (rules 3, 8, 11) | `sop-fail-loud` |
| A change to a projection system, freshness gate, what counts as a move, or what is published | `sop-owner-decision` |
| Committing; opening/merging a PR; editing this file (line-ceiling ratchet: detail goes to docs/memory/) | `safe-commit` / `sop-ship-pr` / `sop-project-guide` |
