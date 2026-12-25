# Design principles

How the board and Game Day should look and behave. The settled details are in `docs/memory/board.md` and the 2026-09-24 rows of `docs/DECISIONS.md`. The shared styles and scripts are `src/gridiron/theme.py`.

Lines marked **(inferred)** are conclusions, not something the repo states. Owner: correct or delete them.

## Principles

1. **The decision comes first.** The first phone screen holds the move, what it costs, the one thing to check and the deadline. Reasoning sits under "Why & details".
2. **At most three cards.** Two pickups that cost the same player are one card, either or.
3. **Warnings stay in view.** The DEGRADED banner, the IR-slot lock and an expired page are never folded away. Provenance and diagnostics are.
4. **Lime means go.** It marks the primary state only. Amber means check, red means act now or broken, cyan means conditional or a link.
5. **Say it in words.** "UNKNOWN, not 0" beats a dash alone. A label says what the evidence supports: UNVALIDATED, CONDITIONAL, UNVERIFIED.
6. **Every number has an as-of time.** Never restamp one.
7. **Nothing changes under the reader.** A newer build is offered with a button. Refresh runs when tapped, and then keeps the open page current. Filters and scroll position survive a reload.
8. **The page keeps its last good data.** A failed refresh says so and leaves the score where it was.

## Phones

- The owner reads this on a phone. No sideways scroll at 375 px, except inside a table's own box.
- Navigation is a bottom tab bar that clears the iPhone home bar.
- Buttons and fields are at least 44 px tall, small filter chips 40 px. Text is 13.5 px or larger, small labels 12 px.

## Always

- One dark theme, no classic look to keep working. **(inferred)**
- Each page is one file: no framework, no CDN, no font download, no tracker.
- Without JavaScript the board still reads in full, and Game Day still shows the build's scores.
- Script text reaches the page through `textContent`. Text written by Python goes through `_e()`.
- Real buttons with `aria-pressed`, status lines with `aria-live`, a visible focus ring.
- Game Day opens on the score. It shows the platform's own points and never a projection.
