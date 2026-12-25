---
name: start-sit
description: Decide this week's lineup from the published Gridiron record — the page's best legal lineup and Action Desk, cross-checked against each player's actual usage trend, with lock deadlines and the Sleeper checks. Use when the owner asks who to start, whether to bench someone, or about a specific slot.
---

# start-sit

## Steps

0. **IR slot first.** If the review header says **LINEUP LOCKED**, or the
   move pre-flight flags a player "IN YOUR IR SLOT WITHOUT AN IR-ELIGIBLE
   TAG", that comes before every start/sit call. Sleeper blocks ALL lineup
   moves until he is moved out, and he cannot be moved after his own
   kickoff. Tell the owner to move him to the bench, dropping someone if
   needed, before the first kickoff of ANY of their players. That may be a
   Thursday or a 9:30 ET international game (ADR-0002).
1. Record: reuse the week's record, or
   `PYTHONPATH=src python scripts/weekly/fetch_record.py`.
2. `PYTHONPATH=src python scripts/weekly/weekly_review.py --record <record>`
   and read three sections:
   - **Action Desk** — each lineup action with its status (ACTIONABLE,
     CONDITIONAL, WITHHELD) and deadline (the first kickoff among the players
     involved);
   - **Projection vs actual usage — start/sit** — every swap where the
     projection prefers one player while the volume trend favours the other;
   - **My roster — actual usage** — ppg and trend per player.
3. Report per slot in question: who the page would start and by how many
   projected points, what usage says, the deadline, and the check. When the
   two disagree, say so and explain both sides; the projection models this
   week's matchup, the trend says which way the role is moving. Do not
   silently pick one.
4. An inactive starter (Out, projected 0) is the highest-value fix of the
   week: lead with it and give the backup the page names.

## Freshness

Injury tags come from Sleeper's projections feed, read again at every build
in the three hours before a kickoff (`gridiron.designations`); the page
prints how old they are and allows 6 h on a game day. When the lineup gate is
WITHHELD the feed could not be used, and every swap is "check in Sleeper
first": read both players' status tags, and act before the deadline. Final
inactives come about 90 minutes before kickoff.

## Never

- Never present a WITHHELD swap as executable, and never change the lineup
  or submit anything in Sleeper.
- Never override the page's lock state: a player whose game has kicked off
  cannot move.
