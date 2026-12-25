# Product principles

What gridiron is for, and how to choose when two good options conflict. The rules are in `docs/memory/rules.md`, the dated decisions in `docs/DECISIONS.md`. Where this page and those disagree, they win.

Lines marked **(inferred)** are conclusions, not something the repo states. Owner: correct or delete them.

## Who it is for

One fantasy manager in one Sleeper league. It answers, each week:

1. Which move, if any, should I make now, and by when?
2. Who should start?
3. Which free agent is about to matter before someone else claims him?
4. Were last week's calls right?

## Principles

1. **It advises, the owner acts.** Nothing is ever submitted to Sleeper.
2. **A move has to help this week's lineup.** A pickup that does not is research, and is labelled so. No filler advice: HOLD is a real answer.
3. **Unknown is not zero.** No box score, no kickoff, no designation: say which one is missing and give no number. A guess that looks like evidence is the worst thing this page can do.
4. **Old evidence loses its vote.** Freshness withholds an action. It does not just add a note, and a page left open withdraws its own moves.
5. **Every number can be recomputed.** A projection carries its parts and its evidence.
6. **No model change without proof.** It must beat the model that has everything already, on seasons it never saw (rule 5). Failed ideas are written down.
7. **Grade the choice, not the outcome.** The rejected side is recorded at decision time. Grades are counted, small samples are called small.
8. **Alerts fire on a change, once.** (rule 8)
9. **Late news matters more than a better decimal.** The misses that led to new features were news misses, not model misses. **(inferred)**
10. **It costs nothing extra to run.** Free data tiers and the included Actions allowance. **(inferred)**

## The owner's calls

Take these to the owner with a recommendation. Do not settle them in code.

- Which projection the page serves, and any blend weight.
- What counts as a move, a freshness limit, or a new alert.
- What is published, and where alerts are sent.
- League settings (`SETTINGS_VERIFIED`), a new skill, a paid or signed-in source.

## Out of scope

- Submitting lineups, claims or trades.
- Live win odds on Game Day. The live scoreboard lives in the nfl-gamezone site.
- Other people's teams, except as the opponent or as "rostered".
- Bidding advice (FAAB) and trade advice. Neither is modelled. **(inferred)**
