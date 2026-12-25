"""verify.py: use the real product end to end on an invented week. OFFLINE.

    python scripts/ci/verify.py

The cloud build's own commands, run as commands, on a made-up season cache:

  Saturday  scripts/weekly/dashboard.py       the board and its archive
            scripts/weekly/weekly_review.py   the written review of that board
  Sunday    scripts/weekly/gameday.py         live scores against that archive
            scripts/cloud/pages_site.py       the public site package
            verify_pages.mjs                  both pages opened and used in jsdom
  Tuesday   scripts/weekly/grade_week.py      the week graded from box scores

The league, schedule, manifest and matchup points come from the scenario rig
(scripts/weekly/gameday_scenarios.py). This file replaces the box scores and
betting lines with invented ones simple enough to project by hand, and adds a
week-3 box score that the pregame board must not read.

EXPECTED holds the answers, worked out by hand below. Never paste in what the
page printed: the point is that two independent readings agree.

Exit 0 passed, 1 a check failed, 2 a tool is missing (the message has the
command). Every child process has its sockets closed; a try to use one fails.
How to read a failure, and what this cannot see: docs/memory/verify.md.
"""
from __future__ import annotations

import csv
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEPS = Path(os.environ.get("GRIDIRON_VERIFY_DEPS")
            or Path.home() / ".cache" / "gridiron-verify")

SATURDAY = "2026-09-26T12:00:00+00:00"
SUNDAY = "2026-09-27T21:00:00+00:00"

#: Text other people control must reach the screen as text (docs/SECURITY.md).
HOSTILE = "</script><i class=\"planted\">x</i>"

# ---------------------------------------------------------------- the week
# Each line is played twice, in weeks 1 and 2. Every team gets exactly 30
# targets and 25 carries a game: "Rest of <TEAM>" takes what the named players
# leave. Yards and touchdowns of receivers and backs are left at 0 on purpose:
# the baseline reads their VOLUME only (rule #6), so they cannot matter.
#
# id, name, position, team, stats per game
QB = ("passing_yards", "passing_tds", "passing_interceptions", "carries", "rushing_yards")
PLAYERS = [
    ("00-0032950", "Carson Wentz", "QB", "MIN", dict(zip(QB, (250, 2, 1, 2, 10)))),   # 17 + 1
    ("00-0039918", "Caleb Williams", "QB", "CHI", dict(zip(QB, (300, 3, 0, 4, 30)))),  # 24 + 3
    ("00-0034855", "Baker Mayfield", "QB", "TB", dict(zip(QB, (200, 1, 1, 2, 10)))),   # 11 + 1
    ("00-0034857", "Josh Allen", "QB", "BUF", dict(zip(QB, (250, 1, 0, 6, 40)))),      # 14 + 4
    ("00-0039851", "Drake Maye", "QB", "NE", dict(zip(QB, (225, 1, 0, 3, 20)))),       # 13 + 2
    ("00-0039150", "Bryce Young", "QB", "CAR", dict(zip(QB, (200, 1, 1, 1, 10)))),     # 11 + 1
    ("00-0032764", "Derrick Henry", "RB", "BAL", {"targets": 2, "carries": 18}),
    ("00-0036275", "D'Andre Swift", "RB", "CHI", {"targets": 4, "carries": 13}),
    ("00-0038134", "Kenneth Walker III", "RB", "KC", {"targets": 3, "carries": 15}),
    ("00-0039139", "Jahmyr Gibbs", "RB", "DET", {"targets": 5, "carries": 15}),
    ("00-0099102", "Ned Foss", "RB", "CLE", {"targets": 2, "carries": 22}),
    ("00-0036322", "Justin Jefferson", "WR", "MIN", {"targets": 10}),
    ("00-0038124", "Christian Watson", "WR", "GB", {"targets": 7.5}),
    ("00-0039064", "Zay Flowers", "WR", "BAL", {"targets": 6}),
    ("00-0039491", "Jalen Coker", "WR", "CAR", {"targets": 9}),
    ("00-0099101", "Abe Reed", "WR", "HOU", {"targets": 4.5}),
    ("00-0033110", "Tyler Higbee", "TE", "LA", {"targets": 4}),
    ("00-0034351", "Dallas Goedert", "TE", "PHI", {"targets": 8}),
    ("00-0037838", "Isaiah Likely", "TE", "NYG", {"targets": 5}),
    # 4 + 3 + 3 extra points - 1 miss = 9; the other kicker 5 + 0 = 5
    ("00-0031136", "Chris Boswell", "K", "PIT",
     {"fg_made_40_49": 1, "fg_made_20_29": 1, "pat_made": 3, "fg_missed": 1}),
    ("00-0099103", "Sol Quist", "K", "DEN", {"fg_made_50_59": 1}),
]
#: Free agents the rig does not have: sleeper id, gsis id, name, position, team.
NEW_FREE_AGENTS = [("99101", "00-0099101", "Abe Reed", "WR", "HOU"),
                   ("99102", "00-0099102", "Ned Foss", "RB", "CLE")]
#: Week 3, played after the board was built. Monster lines, so a board that
#: reads them is obviously wrong; Tuesday's grade reads nothing else.
WEEK3 = {
    "Tyler Higbee": {"targets": 6, "receptions": 5, "receiving_yards": 50},          # 7.5
    "Dallas Goedert": {"targets": 9, "receptions": 4, "receiving_yards": 80,
                       "receiving_tds": 1},                                          # 16
    "Carson Wentz": {"passing_yards": 400, "passing_tds": 5, "carries": 1},          # 36
    "Caleb Williams": {"passing_yards": 150, "passing_tds": 1, "carries": 1},        # 10
    "Zay Flowers": {"targets": 15, "receptions": 2, "receiving_yards": 20},          # 3
    "Ned Foss": {"carries": 30, "rushing_yards": 90, "rushing_tds": 1,
                 "receptions": 2, "targets": 2, "receiving_yards": 10},              # 17
}

# ------------------------------------------------------------- the answers
# Every game is a 44-point pick'em (22 a team, where the line changes nothing)
# except MIN at CHI: total 50, home favoured by 6, so CHI 28 and MIN 22.
#   receiving x (.791 + .042*28) / (.791 + .042*22)     = 1.967 / 1.715  = 1.146939
#   rushing   x (.210 + .0196*28) / (.210 + .0196*22)   = 0.7588 / 0.6412 = 1.183406
# Points per opportunity at this league's half-PPR rules:
#   WR .5*.630 + .1*7.93 + 6*.0493 = 1.4038    TE .36 + .73 + .303 = 1.3930
#   RB .392 + .579 + .1824 = 1.1534            carry .429 + 6*.0309 = 0.6144
# WR and TE: share shrunk with 90 prior targets, of 60 seen: (T + 90p) / 150,
#   times 30 a game = (T + 90p) / 5.  p = .249 for a WR1, .166 for a TE1.
# RB: targets (T + 180*.103) / 240 * 30; carries (C + 30*.535) / 80 * 25.
# QB: two games against three pooled ones, so 0.4 his own + 0.6 the pool.
#   Pool: passing (17+24+11+14+13+11)/6 = 15; carries 18/6 = 3; 12/18 a carry.
# K: 0.4 * 9 + 0.6 * ((9 + 5) / 2) = 7.8
PROJECTED = {
    "Carson Wentz": 17.533,       # .4*17 + 9 = 15.8;  (.8 + 1.8) * 2/3 = 1.7333
    "Derrick Henry": 13.243,      # 22.54/8 * 1.1534 + 52.05*.3125 * .6144
    "D'Andre Swift": 13.943,      # 26.54/8 * 1.1534 * 1.146939 + 42.05*.3125 * .6144 * 1.183406
    "Justin Jefferson": 11.907,   # 42.41/5 * 1.4038
    "Christian Watson": 10.503,   # 37.41/5 * 1.4038
    "Tyler Higbee": 6.391,        # 22.94/5 * 1.393
    "Kenneth Walker": 12.380,     # 24.54/8 * 1.1534 + 46.05*.3125 * .6144
    "Zay Flowers": 9.661,         # 34.41/5 * 1.4038
    "Chris Boswell": 7.800,
    "Dallas Goedert": 8.620,      # 30.94/5 * 1.393
    "Baker Mayfield": 15.133,     # .4*11 + 9 = 13.4;  1.7333
    "Josh Allen": 17.400,         # .4*14 + 9 = 14.6;  (2.4 + 1.8) * 2/3 = 2.8
}
AVAILABLE = {
    "Caleb Williams": 24.015,     # 18.6 * 1.146939 + (1.6 + 1.8) * 2/3 * 1.183406
    "Drake Maye": 16.200,         # .4*13 + 9 = 14.2;  (1.2 + 1.8) * 2/3 = 2
    "Ned Foss": 14.779,           # 22.54/8 * 1.1534 + 60.05*.3125 * .6144
    "Abe Reed": 8.819,            # 31.41/5 * 1.4038
}
STARTERS = 103.362                # the first nine rows of PROJECTED
BEST = 105.591                    # Goedert for Higbee, +2.229
GAINS = {"Caleb Williams": 6.482, "Ned Foss": 5.118}    # for Wentz; for Flowers
#: Actual minus projected for the four roster players with a week-3 line:
#: Wentz 18.467, Higbee 1.109, Goedert 7.380, Flowers 6.661. Mean 8.404.
MISS = 8.404
#: Every field the public feed may have (docs/DECISIONS.md, 2026-12-05).
FEED_KEYS = {"schema", "generated", "season", "week", "phase", "degraded", "board",
             "sources", "actions", "ir_traps", "ir_tags_as_of"}


def missing_tools() -> str:
    for mod in ("pandas", "numpy", "pyarrow", "pydantic_settings"):
        if importlib.util.find_spec(mod) is None:
            return (f"{mod} is missing from this Python. Install the repo's own list:\n"
                    f"  {sys.executable} -m pip install -r requirements.txt")
    if shutil.which("node") is None:
        return "node is missing. The page checks need Node 22 or newer."
    if not (DEPS / "node_modules" / "jsdom").is_dir():
        return ("jsdom is missing. It stays outside the repo:\n"
                f"  npm install --prefix \"{DEPS}\" jsdom@31")
    return ""


_passed = _failed = 0


def check(name: str, ok: bool, got: object = "") -> None:
    global _passed, _failed
    _passed, _failed = _passed + bool(ok), _failed + (not ok)
    print(f"  {'ok  ' if ok else 'FAIL'}  {name}"
          + ("" if ok or got == "" else f"\n          got: {str(got)[:600]}"), flush=True)


def close(a: object, b: float, tol: float = 0.0015) -> bool:
    return isinstance(a, (int, float)) and abs(a - b) <= tol


# ------------------------------------------------------------ the made-up cache
def rig():
    sys.path.insert(0, str(REPO / "src"))
    spec = importlib.util.spec_from_file_location(
        "verify_rig", REPO / "scripts" / "weekly" / "gameday_scenarios.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def box_scores(pd, week3: bool):
    fixtures = REPO / "tests" / "fixtures"
    columns = list(dict.fromkeys(
        list(pd.read_csv(fixtures / "weekly_offense_wk1.csv", nrows=0))
        + list(pd.read_csv(fixtures / "weekly_kickers_wk1.csv", nrows=0))))
    text = {"player_id", "player_display_name", "position", "team", "opponent_team"}
    rows = []

    def add(gid, name, pos, team, week, stats):
        rows.append({**{c: "" if c in text else 0.0 for c in columns},
                     "player_id": gid, "player_display_name": name, "position": pos,
                     "team": team, "season": 2026, "week": week, **stats})

    for week in (1, 2):
        used: dict[str, list[float]] = {}
        for gid, name, pos, team, stats in PLAYERS:
            add(gid, name, pos, team, week, stats)
            t = used.setdefault(team, [0.0, 0.0])
            t[0] += stats.get("targets", 0)
            t[1] += stats.get("carries", 0)
        tight_ends = {p[3] for p in PLAYERS if p[2] == "TE"}
        for i, (team, (targets, carries)) in enumerate(sorted(used.items())):
            add(f"00-00990{i:02d}", f"Rest of {team}", "WR" if team in tight_ends else "TE",
                team, week, {"targets": 30 - targets, "carries": 25 - carries})
    who = {p[1]: p for p in PLAYERS}
    for name, stats in WEEK3.items() if week3 else ():
        gid, _, pos, team, _ = who[name]
        add(gid, name, pos, team, 3, stats)
    return pd.DataFrame(rows)


def build_cache(gs, kind: str, root: Path, *, week3: bool = False) -> Path:
    """The rig's `kind` cache with this file's box scores, lines and names."""
    import pandas as pd

    gs.build(root, kind)
    season = root / "season2026"
    box_scores(pd, week3).to_parquet(season / "weekly_stats.parquet", index=False)
    sched = pd.read_parquet(season / "schedules.parquet")
    wk3 = sched["week"] == 3
    sched.loc[wk3, ["total_line", "spread_line"]] = (44.0, 0.0)
    sched.loc[wk3 & (sched["home_team"] == "CHI"), ["total_line", "spread_line"]] = (50.0, 6.0)
    sched.to_parquet(season / "schedules.parquet", index=False)

    players = json.loads((season / "sleeper_players.json").read_text("utf-8"))
    for sid, gid, name, pos, team in NEW_FREE_AGENTS:
        players[sid] = {"player_id": sid, "full_name": name, "position": pos, "team": team,
                        "injury_status": None, "status": "Active", "gsis_id": gid}
    players["11564"]["full_name"] = "Drake Maye" + HOSTILE     # a free agent
    players["8151"]["full_name"] = "Kenneth Walker" + HOSTILE  # a starter
    (season / "sleeper_players.json").write_text(json.dumps(players), "utf-8")
    with (season / "crosswalk.csv").open(encoding="utf-8", newline="") as f:
        columns = next(csv.reader(f))
    with (season / "crosswalk.csv").open("a", encoding="utf-8", newline="") as f:
        out = csv.DictWriter(f, columns, restval="NA")
        for sid, gid, name, pos, team in NEW_FREE_AGENTS:
            out.writerow({"sleeper_id": sid, "gsis_id": gid, "name": name,
                          "position": pos, "team": team})
    return season


# ------------------------------------------------------------- running commands
_NO_NETWORK = '''\
import os, socket
def _closed(self, address, *a, **k):
    with open(os.environ["VERIFY_NET_LOG"], "a") as f:
        f.write(repr(address) + "\\n")
    raise OSError("verify.py: no network here")
socket.socket.connect = _closed
socket.socket.connect_ex = _closed
def _no_dns(host, *a, **k):
    _closed(None, host)
socket.getaddrinfo = _no_dns
'''


class Commands:
    def __init__(self, work: Path) -> None:
        guard = work / "guard"
        guard.mkdir()
        (guard / "sitecustomize.py").write_text(_NO_NETWORK, "utf-8")
        self.net_log = work / "network.log"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GRIDIRON_")}
        self.env.update(PYTHONPATH=os.pathsep.join((str(guard), str(REPO / "src"))),
                        PYTHONUTF8="1", VERIFY_NET_LOG=str(self.net_log))

    def run(self, script: str, *args: object) -> str:
        p = subprocess.run([sys.executable, str(REPO / script), *map(str, args)],
                           cwd=REPO, env=self.env, capture_output=True, text=True,
                           encoding="utf-8", timeout=120)
        check(f"{script} exits 0", p.returncode == 0, (p.stderr or p.stdout)[-600:])
        return p.stdout + p.stderr


# ------------------------------------------------------------------ the checks
def clean(name: str) -> str:
    return name.replace(HOSTILE, "")


def check_board(rec: dict) -> None:
    got = {clean(p["name"]): p.get("projected") for p in rec["roster"]}
    wrong = {n: (got.get(n), want) for n, want in PROJECTED.items() if not close(got.get(n), want)}
    check(f"{len(PROJECTED)} roster projections match the hand sums", not wrong, wrong)
    check("the defense nobody projected has no number, not 0", got.get("SEA DST", 0) is None, got)
    pool = {clean(c["name"]): c for c in rec["radar"]["candidates"]}
    wrong = {n: (pool.get(n, {}).get("projected"), want) for n, want in AVAILABLE.items()
             if not close(pool.get(n, {}).get("projected"), want)}
    check(f"{len(AVAILABLE)} free-agent projections match, one through a betting line",
          not wrong and len(pool) == len(AVAILABLE), wrong or list(pool))
    check(f"the lineup sums to {STARTERS} and the best legal one to {BEST}",
          close(rec["current_points"], STARTERS) and close(rec["best_points"], BEST),
          (rec["current_points"], rec["best_points"]))
    gains = {n: c.get("lineup_gain") for n, c in pool.items() if c["verdict"] == "LINEUP"}
    check("two free agents improve the lineup, by the right amounts",
          set(gains) == set(GAINS) and all(close(gains[n], g) for n, g in GAINS.items()), gains)
    check("the evidence stops at week 2",
          rec["evidence_boundary"] == 2, rec["evidence_boundary"])
    check("nothing is called stale or missing", rec["degraded"] is False, rec["notes"])


def main() -> int:
    problem = missing_tools()
    if problem:
        print(problem, file=sys.stderr)
        return 2
    started = time.time()
    work = Path(tempfile.mkdtemp(prefix="gridiron-verify-"))
    try:
        story(work)
    except Exception as exc:                                    # noqa: BLE001
        check("the run gets to the end", False, f"{type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n  {_passed} passed, {_failed} failed, {time.time() - started:.0f} s")
    print("VERIFY FAILED" if _failed else "VERIFY PASSED")
    return 1 if _failed else 0


def story(work: Path) -> None:
    gs, cmd = rig(), Commands(work)
    cache, pages, archive, grades = (work / n for n in ("cache", "pages", "archive", "grades"))

    def into(folder: Path) -> tuple:
        return ("--cache-root", cache, "--owner", "fixture_owner", "--write", "--anonymous",
                "--archive-root", archive, "--grades-dir", grades, "--out-dir", folder)

    print("\nSaturday: the board")
    build_cache(gs, "pregame", cache)
    log = cmd.run("scripts/weekly/dashboard.py", *into(pages), "--now", SATURDAY)
    rec = json.loads((pages / "dashboard_latest.json").read_text("utf-8"))
    check_board(rec)
    review = work / "review.md"
    cmd.run("scripts/weekly/weekly_review.py", "--record", pages / "dashboard_latest.json",
            "--out", review)
    text = review.read_text("utf-8")
    check("the review names both pickups", all(n in text for n in GAINS), text[:300])

    print("\nSunday, 5 PM Eastern: Game Day and the public site")
    build_cache(gs, "mixed", cache)
    log += cmd.run("scripts/weekly/gameday.py", "--cache-root", cache, "--owner", "fixture_owner",
                   "--write", "--anonymous", "--archive-root", archive, "--out-dir", pages,
                   "--now", SUNDAY)
    check("Game Day reads 62.10 to 46.64, the platform's own totals",
          "score: 62.1 vs roster #2 46.64" in log and "ahead by 15.46" in log, log[-500:])
    check("the logs name no player", not [n for n in (*PROJECTED, *AVAILABLE) if n in log], log)
    site = work / "site"
    cmd.run("scripts/cloud/pages_site.py", "build", "--source", pages, "--out", site)
    names = sorted(p.name for p in site.iterdir())
    check("the site holds the two pages, the index, the app files and one feed", names == [
        "app.webmanifest", "apple-touch-icon.png", "dashboard_latest.html", "gameday_latest.html",
        "gamezone.json", "icon-192.png", "icon-512.png", "index.html"], names)
    feed = json.loads((site / "gamezone.json").read_text("utf-8"))
    check("the feed is the three moves and the IR warning, no roster or radar",
          set(feed) == FEED_KEYS and len(feed["actions"]) == 3 and len(feed["ir_traps"]) == 1,
          (sorted(feed), len(feed.get("actions", ()))))

    print("\nThe pages, opened and used")
    pages_run = subprocess.run(
        ["node", str(Path(__file__).with_name("verify_pages.mjs")), str(site), str(DEPS)],
        capture_output=True, text=True, encoding="utf-8", timeout=120)
    print(pages_run.stdout, end="")
    lines = pages_run.stdout.splitlines()
    global _passed, _failed
    _passed += sum(1 for x in lines if x.startswith("  ok "))
    _failed += sum(1 for x in lines if x.startswith("  FAIL"))
    check("the page run gets to the end", pages_run.returncode == 0 and "pages done" in lines[-1:],
          pages_run.stderr[-600:])

    print("\nTuesday: the box scores are in")
    season = build_cache(gs, "pregame", cache, week3=True)
    late = work / "late"
    cmd.run("scripts/weekly/dashboard.py", *into(late), "--no-archive", "--now", SATURDAY)
    again = json.loads((late / "dashboard_latest.json").read_text("utf-8"))
    check("Saturday's board built again reads nothing of week 3, and says it is a re-run",
          [p.get("projected") for p in again["roster"]] == [p.get("projected") for p in rec["roster"]]
          and again["best_points"] == rec["best_points"] and again["degraded"] is True,
          (again["best_points"], again["degraded"]))
    cmd.run("scripts/weekly/grade_week.py", "--week", 3, "--season", 2026, "--archive",
            next(archive.rglob("week03_*.json")), "--actuals-cache", season, "--grades-dir", grades)
    with (grades / "season2026.csv").open(encoding="utf-8", newline="") as f:
        row = next(csv.DictReader(f))
    check("the lineup call is graded right, one pickup right and one wrong",
          [row[k] for k in ("ss_direction_agree", "ss_direction_n", "wv_direction_agree",
                            "wv_direction_n", "agree", "scorable")] == ["1", "1", "1", "2", "1", "1"],
          row)
    check(f"the average miss is {MISS}", close(float(row["projection_mae"]), MISS), row)
    check("the public ledger names no player",
          not [n for n in (*PROJECTED, *AVAILABLE) if n in str(row)], row)
    check("no command tried the network", not cmd.net_log.exists(),
          cmd.net_log.read_text() if cmd.net_log.exists() else "")


if __name__ == "__main__":
    sys.exit(main())
