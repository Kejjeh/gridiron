# HANDOFF

Current state and next step only, as of 2026-12-25. Replace a line when it
stops being true; do not append a log. What each PR did is in the git log, why
is in `docs/DECISIONS.md`, and the old logs are in
`docs/memory/handoff_history.md`.

## What runs

- **Cloud build** (`dashboard-artifact.yml`): GitHub's 15-minute schedule is
  best effort and mostly dropped. GameZone's Cloudflare Worker starts the
  builds that matter: every quarter hour from 90 minutes before a kickoff to
  4.5 hours after, plus Wednesday, Friday and Sunday mornings.
- **Projections:** `advanced_v1` and Sleeper stacked (`stack_v1`), then half of
  that and half player props where the props cover him (`props_blend_v1`, from
  the week-16 board). No other serving change after week 14: ground rule 8 of
  the model roadmap.
- **Injury tags** come from Sleeper's projection rows, read at each build in
  the hours before a kickoff, and the once-a-day player map
  (`gridiron.designations`, #61). A tag still expires after 6 hours on a game
  day.
- **Alerts** go to GitHub issue #37 and from there to the owner's phone
  (`gridiron.alerts`).
- **GameZone** reads `gamezone.json` from the public site.
- **Prop collector** (`props-collect.yml`): on, record-only.

## Checks

`smoke.py`, then `verify.py`, then the full suite: `CLAUDE.md`, "Commands".

## Next

1. **Prove #61 on real games.** From 24 September to 24 December the last board
   before a kickoff had lineup advice at 26 of 83 kickoffs. Measure the same
   from the build logs for 25 December on, and check that a player ruled out
   with the inactives has a new tag within minutes.
2. **Offseason,** once the 2026 season is complete: re-test on the full season
   (RB-13 and TE-10 included), `returner_v2`, a redesigned WR-10, and 2026
   participation when it is published.

## Waiting for the owner

- PR #57: one alert per absence, or a weekly reminder.
- Issue #45 items 4 and 5 (drop thresholds; whether a bench player who cannot
  reach the lineup is the cheapest drop), #39 (grading a displaced starter who
  did not play), and #34 (rest-of-season credit for players who stopped
  playing).
- The five lines marked **(inferred)** in `docs/PRODUCT.md`, `docs/DESIGN.md`
  and `docs/SECURITY.md`.
