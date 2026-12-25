# Verify: use the real product end to end

`python scripts/ci/verify.py` (about 5 s, offline). Expect `VERIFY PASSED` on the last line.

Run it after any change to a projection, the lineup or waiver logic, the board, Game Day, `theme.py`, the site package or grading, and when reviewing someone else's PR. Do not say that the board works on the strength of unit tests alone.

It runs the cloud build's own commands on an invented week and compares them with sums done by hand:

1. **Saturday.** `dashboard.py` and `weekly_review.py`: 16 projections, the best lineup, the two pickups and their gains.
2. **Sunday.** `gameday.py` against the board's archive, then `pages_site.py`. Both packaged pages open in jsdom: sort, search, filter, a deep link, a page left open past kickoff, a newer build, Refresh, a refused refresh.
3. **Tuesday.** The box scores arrive. Saturday's board built again must not read them. `grade_week.py` grades the calls.

The league and schedule come from the scenario rig (`dashboard_scenarios.py`, `gameday_scenarios.py`). Use the rig itself for more states of the page: stale, missing, sparse, a commissioner override.

Exit 2 means a tool is missing, and the message has the one command. jsdom stays outside the repo.

## When it fails

Decide which side is wrong before editing either.

- **The product:** fix it.
- **The expectation,** because behaviour was meant to change: redo the sum in `verify.py` by hand and change the constant with its working. Never paste what the page printed.

A change that adds a page control, a site file, a feed field or a Sleeper address needs a line in `verify.py` or `verify_pages.mjs` in the same PR.

## What it cannot see

- **Layout.** jsdom has no layout engine. For visible changes run `dashboard_scenarios.py --screenshot --browser` and `gameday_scenarios.py --screenshot --browser` where Chromium exists. They say UNAVAILABLE where it does not.
- **The served model.** The invented week is week 3, so the page runs the usage baseline. The advanced model, the Sleeper stack and the prop blend start later in the season and are covered by `test_advanced_model.py`, `test_stack_serving.py` and `test_propsfeed.py`.
- **Real data, the pull, the cloud run and the alerts.** In season, use the `live-check` skill for a week in progress and `miss-postmortem` when the board missed something.

Then run the smoke check and the full suite. Report which steps ran, on which commit, and name what you did not check.

Nothing here submits anything to Sleeper.

## Lessons from past mistakes

When a review finds a mistake that could happen again, the fix PR adds a test for it. If a test can't catch it, the PR adds one line here instead. Keep this list short, and drop a line once a test covers it.

- An alert key that contains the week changes on Tuesday, so the same news is sent twice (#58).
- A tie needs a rule. Two backs with the same weight came out in alphabetical order under a "depth chart first" label (#56).
- Read a new alert as its reader would: is there anything to do, by when, in Eastern time (#59, #60).
