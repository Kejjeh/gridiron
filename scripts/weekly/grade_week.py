"""grade_week.py — grade a finished week's advice against what actually happened.

    PYTHONPATH=src python scripts/weekly/grade_week.py --week 3 \
        --archives data/outputs/cloud/0056_.../ledger/decisions \
        --actuals-record data/outputs/cloud/0056_.../outputs/dashboard/dashboard_latest.json \
        [--before 2026-09-27T17:00:00Z] [--acted KEY ...] [--declined KEY ...]

Rule #7 says grade the choice, not the projection, and do it from numbers
frozen at decision time. `gridiron.decisions.grade_archive` already does
that; nothing ran it. This script:

  1. picks ONE archive for the week — the latest one built before `--before`
     (e.g. the Sunday early kickoff), or by default the latest built while
     the week was still pregame — and says which;
  2. reads actual league points for that week by gsis id — from nflverse
     directly (`--actuals-nflverse`, the most complete: every player with a
     stat line, and every team defense as `DEF:<team>`), a season cache (`--actuals-cache`), or a LATER record's
     usage block (`--actuals-record`, offline, but it only holds players who
     are still yours or still available) — never from the archive itself;
  3. prints every graded comparison (names — stdout only) and the shoot-outs
     (skill positions together; kickers and team defenses each apart), and
  4. upserts ONE aggregate row per (season, week, archive) into
     data/ledger/grades/season<YYYY>.csv — counts and rates only, no player
     names or ids — so accuracy accumulates across the season.

Cloud mode (`--finished`), run by the dashboard workflow every build:

    PYTHONPATH=src python scripts/weekly/grade_week.py --finished \
        --archives data/ledger/decisions --pins .carry/pins \
        --carry-grades .carry/grades

pins each week's board (the latest built before its main-slate kickoff;
`gridiron.grading.pin_weeks`), then grades every week that is FINAL in the
schedule and has no ledger row yet, from the season cache the pull step
already fetched (`--actuals-cache`, default this season's cache; no extra
download). It prints counts only, because the
workflow log is public, and carries the ledger between runs.

`--acted` / `--declined` take a comparison key exactly as printed
(`start_sit:FLEX:<held id>:<alternative id>`) and are the ONLY way a row
becomes an observed owner decision; the program never infers what the owner
did from the roster.
"""
from __future__ import annotations

import argparse
import csv
import math
import json
import shutil
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

from gridiron.decisions import (ACTED, DECLINED, Grade, actual_key, archive_stamp,
                                grade_archive, read_archive)
from gridiron.ids import nflverse_team
from gridiron.paths import LEDGER
from gridiron.trends import actuals_from_usage

GRADES_DIR = LEDGER / "grades"
FIELDS = ("season", "week", "archive", "archive_built", "graded", "ungradeable",
          "scorable", "agree", "direction_n", "direction_agree",
          # the same rate split by kind (#28 option C, owner 2026-11-18): one
          # counted comparison per slot (option B), waivers graded against the
          # starter the add displaces (option A). Blank on a row graded before
          # the split; such a row's direction_* counted every pair, pooled.
          "ss_direction_n", "ss_direction_agree", "wv_direction_n", "wv_direction_agree",
          "withheld",
          "unverified", "decisions", "projection_mae", "projection_n",
          "shootout_n", "shootout_pairs",
          "page_pairwise", "baseline_v1_pairwise", "sleeper_pairwise", "blend_pairwise",
          "stack_pairwise", "page_mae", "baseline_v1_mae", "sleeper_mae", "blend_mae",
          "stack_mae", "adv_v1_pairwise", "adv_v1_mae",
          # the prop market (record-only), scored on the players it covers;
          # mkt_* are the page and Sleeper on exactly those players
          "market_v1_pairwise", "market_v1_mae", "mkt_n", "mkt_pairs",
          "mkt_page_pairwise", "mkt_page_mae", "mkt_sleeper_pairwise", "mkt_sleeper_mae",
          # kickers and team defenses, graded apart (their points never
          # share a scale with a receiver's): pairs within the position
          "k_n", "k_pairs", "k_page_pairwise", "k_baseline_v1_pairwise",
          "k_sleeper_pairwise", "k_stack_pairwise",
          "k_mkt_n", "k_mkt_pairs", "k_mkt_page_pairwise", "k_mkt_sleeper_pairwise",
          "k_mkt_market_v1_pairwise",
          "def_n", "def_pairs", "def_page_pairwise", "def_sleeper_pairwise",
          "def_stack_pairwise",
          # P(win) on every league matchup the board recorded (counts and
          # means only): the live check of the calibration
          "pwin_n", "pwin_brier", "pwin_logloss", "pwin_raw_brier", "pwin_raw_logloss",
          "pwin_fav_stated", "pwin_fav_won",
          "graded_at")
#: The P(win) ledger columns, in FIELDS order.
PWIN_FIELDS = ("pwin_n", "pwin_brier", "pwin_logloss", "pwin_raw_brier", "pwin_raw_logloss",
               "pwin_fav_stated", "pwin_fav_won")

#: The systems the weekly shoot-out scores on identical players:
#:   page         the projection the page used (stack_v1 where Sleeper's
#:                pre-kickoff number was in, advanced_v1 otherwise)
#:   baseline_v1  the model before advanced stats (record `contenders`)
#:   adv_v1       advanced_v1 alone, no outside number (record `contenders`;
#:                boards before 2026-10-15 carry it only as `page`)
#:   sleeper      Sleeper's pre-kickoff projection (record `shadow`)
#:   blend        (page + sleeper) / 2
#:   stack        advanced + Sleeper (record `contenders`)
#:   market_v1    the player-prop market, record-only (record `contenders`;
#:                boards from 2026-11-02 with a derived prop file)
#: A system an archive does not carry is simply absent from that week.
#: market_v1 covers only players with props, so it is NOT required of every
#: player in the main shoot-out (that would shrink the page's own grade to
#: the market's players); it is scored in a second pass on the players it
#: covers, with the page and Sleeper on exactly those players (`mkt_*`).
SYSTEMS = ("page", "baseline_v1", "adv_v1", "sleeper", "blend", "stack", "market_v1")
MARKET = "market_v1"
#: Contenders the main shoot-out requires of every scored player when present.
MAIN_CONTENDERS = ("baseline_v1", "adv_v1", "stack")
#: Pairs are formed only among players the shadow projected at least this
#: high — the same "fantasy-relevant" cut as the 2025 backtest.
SHOOTOUT_MIN = 5.0
SKILL = ("QB", "RB", "WR", "TE")
#: K and DEF each form their own shoot-out; every starting kicker and
#: defense is fantasy-relevant, so no projection floor.
SPECIAL = {"k": ("K",), "def": ("DEF",)}


def direction(grade: Grade, kind: str | None = None) -> tuple[int, int]:
    """(agree, n) over the graded comparisons the page counts, withheld and
    unverified ones included; `kind` ("start_sit" | "waiver") narrows it.
    This is the projection's directional hit rate, not the advice's: on game
    days the page withholds most comparisons (stale designations), so without
    it a season could pass with no measure of the model at all. It is stored
    and printed under its own name and never merged with `agree`.

    Owner decision 2026-11-18 (#28): only each slot's ONE counted comparison
    (`GradedComparison.primary`, option B) counts, so seven kicker adds
    against one starting kicker are one call, not seven."""
    rows = [c for c in grade.comparisons if c.status == "graded" and c.primary
            and (kind is None or c.kind == kind)
            and c.projected_edge is not None and c.realized_edge is not None
            and c.projected_edge != 0 and c.realized_edge != 0]
    # a realized tie is neither side right; counting it would score every tie
    # a hit for a negative edge (every waiver claim is one) and a miss for a
    # positive one
    return sum(1 for c in rows if (c.projected_edge > 0) == (c.realized_edge > 0)), len(rows)


def _time(text: str) -> datetime:
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def week_archives(root: Path, season: int, week: int) -> list[tuple[datetime, Path, dict]]:
    """Every readable archive of one week, oldest first. `root` may be the
    decisions dir or its season<YYYY> subdirectory."""
    folder = root / f"season{season}" if (root / f"season{season}").is_dir() else root
    out = []
    for path in folder.glob(f"week{week:02d}_*.json"):
        stamp = archive_stamp(path)
        try:
            blob = read_archive(path)
        except (OSError, ValueError) as exc:
            # Said, not skipped in silence: grading a different archive than
            # the one the page froze would weaken rule #7 without a trace.
            print(f"[grade] archive {path.name} not readable ({type(exc).__name__}: {exc}); "
                  f"skipped", file=sys.stderr)
            continue
        if stamp is not None and int(blob.get("week") or -1) == week:
            out.append((stamp, path, blob))
    return sorted(out, key=lambda x: (x[0], x[1].name))


def pick_archive(archives: Sequence[tuple[datetime, Path, dict]], *,
                 before: datetime | None) -> tuple[tuple[datetime, Path, dict] | None, str]:
    if before is not None:
        eligible = [a for a in archives if a[0] < before]
        why = f"the latest built before {before.isoformat()}"
    else:
        eligible = [a for a in archives if a[2].get("phase") == "pregame"]
        why = "the latest built while the week was still pregame"
    return (eligible[-1] if eligible else None), why


def actuals_from_record(path: Path, week: int) -> dict[str, float]:
    blob = json.loads(path.read_text(encoding="utf-8"))
    return actuals_from_usage(blob.get("usage"), week)


def actuals_from_cache(season_dir: Path, season: int, week: int) -> dict[str, float]:
    """Actual points from a season cache (weekly_stats + snap_counts +
    crosswalk), scored by `gridiron.usage` — the local path."""
    from gridiron.ids import Crosswalk
    from gridiron.ingest import Manifest
    from gridiron.usage import player_weeks
    m = Manifest.load(season_dir, season)
    weekly = m.read_frame("weekly_stats")
    snaps = m.read_frame("snap_counts")
    cw = m.file("crosswalk")
    if weekly is None or cw is None:
        raise SystemExit(f"[grade] {season_dir} has no weekly_stats/crosswalk")
    frame = player_weeks(weekly, snaps, Crosswalk.from_csv(cw))
    rows = frame.loc[frame["week"] == week]
    return {str(g): float(p) for g, p in zip(rows["gsis_id"], rows["league_points"])
            if g and p == p}


def actuals_from_nflverse(season: int, week: int) -> dict[str, float]:
    """Actual points for EVERY player with a stat line that week, straight from
    nflverse (public, read-only), scored by `gridiron.usage.score_frame`. The
    most complete source: an add claimed by another manager since still has
    a line here, where a later record's usage block no longer holds him.
    Team defenses are keyed `DEF:<team>` (`gridiron.scoring.defense_points`
    via `gridiron.models.advanced.defense_history`)."""
    import nflreadpy as nfl
    from gridiron.usage import score_frame
    weekly = nfl.load_player_stats([season], summary_level="week").to_pandas()
    rows = score_frame(weekly.loc[weekly["week"] == week])
    out = {str(g): float(p) for g, p in zip(rows["player_id"], rows["league_points"])
           if g and p == p}
    try:
        from gridiron.models.advanced import defense_history
        dh = defense_history(nfl.load_team_stats([season], summary_level="week").to_pandas(),
                             nfl.load_schedules([season]).to_pandas())
    except Exception as exc:                                   # noqa: BLE001
        print(f"[grade] team defenses not graded: {exc}", file=sys.stderr)
        return out
    return {**out, **defense_actuals(dh, week)}


def defense_actuals(dhist, week: int) -> dict[str, float]:
    """`DEF:<team>` -> league DEF points, only for games with a final score."""
    wk = dhist.loc[(dhist["week"] == week) & dhist["points_allowed"].notna()]
    return {f"DEF:{t}": float(p) for t, p in zip(wk["team"], wk["dst_points"])}


# `actual_key` (gsis id, or `DEF:<team>`) lives in gridiron.decisions now, so
# the waiver grader keys team defenses the same way (#28 item 2); it is
# imported above and stays importable from here for the research scripts.


def league_pwin(archive: Mapping[str, object],
                actuals: Mapping[str, float]) -> dict | None:
    """Every league matchup the board recorded with a P(win), scored by what
    its recorded starters actually put up (`actuals`, league points; a
    starter with no stat line scored 0, which is what a lineup gets from a
    player who did not play).

    The starters are the ones set when the board was built, so this grades
    the FORMULA on those lineups, not the league's final result after later
    lineup changes. A matchup is skipped when a starter has no key (an
    unresolved id) or the two totals tie. None when the board recorded no
    league matchups (boards before 2026-10-15)."""
    rows = archive.get("league_matchups")
    if not isinstance(rows, list) or not rows:
        return None
    eps = 1e-6
    n = skipped = fav_won = 0
    brier = logloss = raw_brier = raw_logloss = fav_stated = 0.0
    for m in rows:
        if not isinstance(m, Mapping):
            skipped += 1
            continue
        p, raw = m.get("pwin"), m.get("pwin_raw")
        sides = m.get("starters")
        if p is None or raw is None or not isinstance(sides, list) or len(sides) != 2 \
                or any(not (s or {}).get("key") for side in sides for s in side):
            skipped += 1
            continue
        totals = [sum(float(actuals.get(str(s["key"]), 0.0)) for s in side) for side in sides]
        if totals[0] == totals[1]:
            skipped += 1
            continue
        y = 1.0 if totals[0] > totals[1] else 0.0
        p, raw = float(p), float(raw)
        n += 1
        brier += (p - y) ** 2
        raw_brier += (raw - y) ** 2
        logloss -= math.log(min(max(p if y else 1 - p, eps), 1 - eps))
        raw_logloss -= math.log(min(max(raw if y else 1 - raw, eps), 1 - eps))
        fav = max(p, 1 - p)
        fav_stated += fav
        fav_won += int((p >= 0.5) == bool(y))
    if not n:
        return {"pwin_n": 0, "skipped": skipped}
    return {"pwin_n": n, "pwin_brier": round(brier / n, 4), "pwin_logloss": round(logloss / n, 4),
            "pwin_raw_brier": round(raw_brier / n, 4),
            "pwin_raw_logloss": round(raw_logloss / n, 4),
            "pwin_fav_stated": round(fav_stated / n, 4), "pwin_fav_won": fav_won,
            "skipped": skipped}


def shootout(archive: Mapping[str, object], actuals: Mapping[str, float], *,
             min_proj: float = SHOOTOUT_MIN,
             positions: Sequence[str] = SKILL, market: bool = False) -> dict | None:
    """Every system the archive carries, on the SAME players, against actual
    points: MAE, and the start/sit success rate — over every pair at one
    position (both Sleeper-projected >= `min_proj`, actuals not tied), the
    share each system ordered the way the points did.

    Scored players: Sleeper number captured before their kickoff, a page
    projection that was not withheld, an actual, and a number from every
    system present. Returns None when the archive carries no shadow.

    `market=True` is the market pass: the same scoring with `market_v1`
    required too, so it runs on the players the market covers (None when the
    archive carries no market number for this group). The main pass never
    requires it."""
    shadow = archive.get("shadow") or {}
    sp = shadow.get("players") if isinstance(shadow, Mapping) else None
    if not sp:
        return None
    people = [(p.get("sleeper_id"), p) for p in archive.get("roster") or []]
    radar = archive.get("radar") or {}
    people += [(c.get("id"), c) for c in radar.get("candidates") or []]
    people = [(sid, p) for sid, p in people if str(p.get("position")) in positions]
    group = {str(sid or "") for sid, _ in people}
    cont = archive.get("contenders") or {}
    # a contender joins when it covers this position group at all (the old
    # baseline never projected a team defense, so it sits DEF out)
    wanted = MAIN_CONTENDERS + ((MARKET,) if market else ())
    extra = {k: cont.get(k) or {} for k in wanted
             if isinstance(cont, Mapping) and isinstance(cont.get(k), Mapping)
             and group & set(cont.get(k) or {})}
    if market and MARKET not in extra:
        return None
    systems = ["page"] + [k for k in ("baseline_v1", "adv_v1") if k in extra] \
        + ["sleeper", "blend"] + [k for k in ("stack", MARKET) if k in extra]
    rows, seen = [], set()
    for sid, p in people:
        sid = str(sid or "")
        entry = sp.get(sid) if isinstance(sp, Mapping) else None
        if not sid or sid in seen or not isinstance(entry, Mapping):
            continue
        seen.add(sid)
        ours, theirs = p.get("projected"), entry.get("points")
        actual = actuals.get(actual_key(p))
        if (not entry.get("pre_kickoff") or p.get("withheld") or ours is None
                or theirs is None or actual is None):
            continue
        row = {"position": p.get("position"), "actual": float(actual),
               "page": float(ours), "sleeper": float(theirs),
               "blend": (float(ours) + float(theirs)) / 2.0}
        for k, table in extra.items():
            row[k] = table.get(sid)
        if any(row.get(k) is None for k in systems):
            continue
        rows.append(row)
    if not rows:
        return {"n": 0, "pairs": 0, "systems": systems}
    out: dict = {"n": len(rows), "systems": systems}
    for sname in systems:
        out[f"{sname}_mae"] = round(sum(abs(r[sname] - r["actual"]) for r in rows)
                                    / len(rows), 3)
    hits, pairs = dict.fromkeys(systems, 0), 0
    rel = [r for r in rows if r["sleeper"] >= min_proj]
    for i, a in enumerate(rel):
        for b in rel[i + 1:]:
            if a["position"] != b["position"] or a["actual"] == b["actual"]:
                continue
            pairs += 1
            truth = a["actual"] > b["actual"]
            for sname in systems:
                if a[sname] != b[sname] and (a[sname] > b[sname]) == truth:
                    hits[sname] += 1
    out["pairs"] = pairs
    for sname in systems:
        out[f"{sname}_pairwise"] = round(hits[sname] / pairs, 4) if pairs else None
    return out


def special_shootouts(archive: Mapping[str, object],
                      actuals: Mapping[str, float]) -> dict[str, dict]:
    """The K and DEF shoot-outs, each within its own position."""
    out = {}
    for g, positions in SPECIAL.items():
        res = shootout(archive, actuals, min_proj=0.0, positions=positions)
        if res:
            out[g] = res
    return out


def market_shootouts(archive: Mapping[str, object],
                     actuals: Mapping[str, float]) -> dict[str, dict]:
    """The market passes: skill positions together and kickers apart (team
    defenses have no market contender). Empty when the board carried none."""
    out = {}
    skill = shootout(archive, actuals, market=True)
    if skill:
        out["skill"] = skill
    k = shootout(archive, actuals, min_proj=0.0, positions=SPECIAL["k"], market=True)
    if k:
        out["k"] = k
    return out


def market_fields(market: Mapping[str, Mapping[str, object]] | None) -> dict[str, object]:
    """The ledger's market columns from `market_shootouts` ('' when absent)."""
    skill = (market or {}).get("skill") or {}
    k = (market or {}).get("k") or {}

    def val(blob, key):
        v = blob.get(key)
        return "" if v is None else v
    return {"market_v1_pairwise": val(skill, "market_v1_pairwise"),
            "market_v1_mae": val(skill, "market_v1_mae"),
            "mkt_n": val(skill, "n"), "mkt_pairs": val(skill, "pairs"),
            "mkt_page_pairwise": val(skill, "page_pairwise"), "mkt_page_mae": val(skill, "page_mae"),
            "mkt_sleeper_pairwise": val(skill, "sleeper_pairwise"),
            "mkt_sleeper_mae": val(skill, "sleeper_mae"),
            "k_mkt_n": val(k, "n"), "k_mkt_pairs": val(k, "pairs"),
            "k_mkt_page_pairwise": val(k, "page_pairwise"),
            "k_mkt_sleeper_pairwise": val(k, "sleeper_pairwise"),
            "k_mkt_market_v1_pairwise": val(k, "market_v1_pairwise")}


def aggregate(grade: Grade, season: int, archive: Path, built: datetime,
              shoot: Mapping[str, object] | None = None,
              special: Mapping[str, Mapping[str, object]] | None = None,
              league: Mapping[str, object] | None = None,
              market: Mapping[str, Mapping[str, object]] | None = None) -> dict:
    agree, n = grade.agreement()
    d_agree, d_n = direction(grade)
    ss_agree, ss_n = direction(grade, "start_sit")
    wv_agree, wv_n = direction(grade, "waiver")
    extra = {}
    for f in FIELDS:
        g, _, key = f.partition("_")
        if g in SPECIAL and key and not key.startswith("mkt_"):
            v = ((special or {}).get(g) or {}).get(key)
            extra[f] = "" if v is None else v
    return {"season": season, "week": grade.week, "archive": archive.name,
            "archive_built": built.isoformat(timespec="seconds"),
            "graded": sum(1 for c in grade.comparisons if c.status == "graded"),
            "ungradeable": grade.ungradeable, "scorable": n, "agree": agree,
            "direction_n": d_n, "direction_agree": d_agree,
            "ss_direction_n": ss_n, "ss_direction_agree": ss_agree,
            "wv_direction_n": wv_n, "wv_direction_agree": wv_agree,
            "withheld": len(grade.withheld), "unverified": len(grade.unverified),
            "decisions": len(grade.decisions),
            "projection_mae": "" if grade.projection_mae is None else grade.projection_mae,
            "projection_n": grade.projection_n,
            "shootout_n": (shoot or {}).get("n", ""),
            "shootout_pairs": (shoot or {}).get("pairs", ""),
            **{f"{s}_{m}": "" if (shoot or {}).get(f"{s}_{m}") is None
               else shoot[f"{s}_{m}"] for s in SYSTEMS if s != MARKET
               for m in ("pairwise", "mae")},
            **extra,
            **market_fields(market),
            **{f: "" if (league or {}).get(f) is None else league[f] for f in PWIN_FIELDS},
            "graded_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def upsert(path: Path, row: Mapping[str, object]) -> list[dict]:
    """Replace the row for the same (season, week, archive); keep the rest."""
    rows: list[dict] = []
    if path.exists():
        with path.open(encoding="utf-8", newline="") as fh:
            rows = [r for r in csv.DictReader(fh)
                    if (r["season"], r["week"], r["archive"])
                    != (str(row["season"]), str(row["week"]), str(row["archive"]))]
    rows = [{k: r.get(k, "") for k in FIELDS} for r in rows]
    rows.append({k: row[k] for k in FIELDS})
    rows.sort(key=lambda r: (int(r["season"]), int(r["week"]), r["archive"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    return rows


def _split_row(r: Mapping[str, object]) -> bool:
    from gridiron.grading import _split          # one rule with the board
    return _split(r)["ss_n"] is not None


def direction_line(rows: Sequence[Mapping[str, object]]) -> str:
    """The direction rates, season to date: split rows (#28) apart, rows
    graded before the split pooled and labelled, never added together."""
    def tot(rs, a, n):
        return (sum(int(r.get(a) or 0) for r in rs), sum(int(r.get(n) or 0) for r in rs))
    new = [r for r in rows if _split_row(r)]
    old = [r for r in rows if not _split_row(r)]
    parts = []
    if new:
        ss, wv = (tot(new, "ss_direction_agree", "ss_direction_n"),
                  tot(new, "wv_direction_agree", "wv_direction_n"))
        parts.append(f"projection direction, one counted comparison per slot: start/sit "
                     f"{ss[0]}/{ss[1]}, waiver vs the displaced starter {wv[0]}/{wv[1]}")
    if old:
        a, n = tot(old, "direction_agree", "direction_n")
        parts.append(f"projection direction {a}/{n}" + (f" ({a / n:.0%})" if n else "")
                     + (" over weeks graded before #28 (pooled, not comparable)" if new else ""))
    return "; ".join(parts) or "no projection direction graded"


def season_line(rows: Sequence[Mapping[str, object]]) -> str:
    agree = sum(int(r["agree"]) for r in rows)
    n = sum(int(r["scorable"]) for r in rows)
    maes = [(float(r["projection_mae"]), int(r["projection_n"])) for r in rows
            if str(r["projection_mae"]) not in ("", "None")]
    mae = (sum(m * k for m, k in maes) / sum(k for _, k in maes)) if maes else None
    return (f"season to date over {len(rows)} graded archive(s): endorsed advice "
            f"pointed the right way {agree}/{n}"
            + (f" ({agree / n:.0%})" if n else "")
            + "; " + direction_line(rows)
            + (f"; roster projection MAE {mae:.2f}" if mae is not None else "")
            + shootout_line(rows))


def shootout_line(rows: Sequence[Mapping[str, object]]) -> str:
    """Season-to-date shoot-out, pairs-weighted, over weeks that have one."""
    done = [r for r in rows if str(r.get("shootout_pairs") or "0") not in ("", "0")]
    if not done:
        return "; no shoot-out yet (archives carry no shadow projections)"
    pairs = sum(int(r["shootout_pairs"]) for r in done)
    rate = {}
    for sname in SYSTEMS:
        if sname == MARKET:
            continue                     # its own players and pairs: the clause below
        have = [r for r in done if str(r.get(f"{sname}_pairwise") or "") not in ("", "None")]
        n = sum(int(r["shootout_pairs"]) for r in have)
        if n:
            rate[sname] = sum(float(r[f"{sname}_pairwise"]) * int(r["shootout_pairs"])
                              for r in have) / n
    line = ("; start/sit shoot-out over " + f"{pairs} pairs in {len(done)} week(s): "
            + ", ".join(f"{k} {v:.1%}" for k, v in rate.items()))
    mk = [r for r in rows if str(r.get("mkt_pairs") or "0") not in ("", "0")]
    if mk:
        n = sum(int(r["mkt_pairs"]) for r in mk)
        parts = []
        for label, col in ((MARKET, "market_v1_pairwise"), ("page", "mkt_page_pairwise"),
                           ("sleeper", "mkt_sleeper_pairwise")):
            got = [r for r in mk if str(r.get(col) or "") not in ("", "None")]
            k = sum(int(r["mkt_pairs"]) for r in got)
            if k:
                parts.append(f"{label} {sum(float(r[col]) * int(r['mkt_pairs']) for r in got) / k:.1%}")
        line += (f"; {MARKET} (record-only) on the {n} pairs it covers in {len(mk)} week(s): "
                 + ", ".join(parts))
    for g in SPECIAL:
        have = [r for r in rows if str(r.get(f"{g}_pairs") or "0") not in ("", "0")]
        if not have:
            continue
        n = sum(int(r[f"{g}_pairs"]) for r in have)
        parts = []
        for sname in SYSTEMS:
            got = [r for r in have if str(r.get(f"{g}_{sname}_pairwise") or "") not in ("", "None")]
            k = sum(int(r[f"{g}_pairs"]) for r in got)
            if k:
                parts.append(f"{sname} {sum(float(r[f'{g}_{sname}_pairwise']) * int(r[f'{g}_pairs']) for r in got) / k:.1%}")
        line += f"; {g.upper()} over {n} pairs: " + ", ".join(parts)
    return line


def render(grade: Grade, names: Mapping[str, str]) -> list[str]:
    out = ["| kind | slot | held | alternative | projected edge | actual edge | status "
           "| counted | key |",
           "|---|---|---|---|---|---|---|---|---|"]
    for c in grade.comparisons:
        out.append(f"| {c.kind} | {c.slot} | {names.get(c.held_id, c.held_id)} | "
                   f"{names.get(c.alternative_id, c.alternative_id)} | "
                   f"{c.projected_edge if c.projected_edge is not None else '—'} | "
                   f"{c.realized_edge if c.realized_edge is not None else '—'} | "
                   f"{c.status} ({c.label()}{'; ' + c.reason if c.reason else ''}) | "
                   f"{'yes' if c.primary else 'no (not the slot top pick)'} | `{c.key}` |")
    return out


def merge_ledger(path: Path, rows: Sequence[Mapping[str, object]]) -> int:
    """Add every row of a carried ledger whose (season, week, archive) the
    local ledger does not hold yet; return how many were added. A row both
    files hold is left as the local file has it."""
    from gridiron.grading import read_ledger
    have = {(str(r["season"]), str(r["week"]), str(r["archive"])) for r in read_ledger(path)}
    added = 0
    for r in rows:
        key = (str(r["season"]), str(r["week"]), str(r["archive"]))
        if key in have:
            continue
        upsert(path, {k: r.get(k, "") for k in FIELDS})
        have.add(key)
        added += 1
    return added


def defense_actuals_from_cache(season_dir: Path, season: int, week: int) -> dict[str, float]:
    """`DEF:<team>` actuals from the advanced model's saved inputs, which the
    pull step writes beside the season cache. {} when they are absent."""
    from gridiron.models.advanced import load_inputs
    blob = load_inputs(season_dir, season)
    dh = None if blob is None else blob.get("defense")
    if dh is None or len(dh) == 0 or "points_allowed" not in dh:
        return {}
    return defense_actuals(dh, week)


def run_finished(args: argparse.Namespace) -> int:
    """Pin, then grade every final week nobody has graded. Counts only."""
    from gridiron import grading
    from gridiron.carryover import inspect_archive
    from gridiron.ingest import Manifest
    from gridiron.league_config import SEASON_YEAR

    from gridiron.ingest import season_cache

    season = int(args.season or SEASON_YEAR)
    now = datetime.now(timezone.utc)
    cache = args.actuals_cache or season_cache(season)
    ledger_path = args.grades_dir / f"season{season}.csv"
    carry = (args.carry_grades / f"season{season}.csv") if args.carry_grades else None
    if carry is not None:
        carried = grading.read_ledger(carry)
        if carried:
            print(f"[grade] carried ledger: {merge_ledger(ledger_path, carried)} row(s) added "
                  f"of {len(carried)}")
        else:
            print("[grade] no carried ledger to merge (first run, or the cache was evicted)")
    try:
        schedule = Manifest.load(cache, season).read_frame("schedules")
    except Exception as exc:                                   # noqa: BLE001
        schedule = None
        print(f"[grade] the season cache could not be read ({type(exc).__name__})")
    if schedule is None:
        print("[grade] no schedule in the season cache; nothing pinned or graded")
        return 0

    folder = args.archives / f"season{season}"
    folder = folder if folder.is_dir() else args.archives
    weeks = set()
    for p in folder.glob("week*.json"):
        try:
            weeks.add(int(p.name[4:6]))
        except ValueError:
            continue
    cutoffs = {w: grading.main_slate_kickoff(schedule, w) for w in sorted(weeks)}
    for line in grading.pin_weeks(args.archives, args.pins, season=season,
                                  cutoffs=cutoffs).lines():
        print(f"[grade] {line}")

    rows = grading.read_ledger(ledger_path)
    done = grading.graded_weeks(rows, season)
    for week, pin in sorted(grading.pinned(args.pins, season).items()):
        if week in done:
            continue
        if not grading.week_is_final(schedule, week):
            print(f"[grade] week {week}: not final yet; waits")
            continue
        verdict = inspect_archive(pin, season=season, now=now, max_age_days=400)
        if not verdict.accepted:
            print(f"[grade] week {week}: pinned board refused: {verdict.reason}")
            continue
        try:
            actuals = actuals_from_cache(cache, season, week)
        except SystemExit as exc:
            print(f"[grade] week {week}: no actuals in the season cache ({exc})")
            continue
        if not actuals:
            print(f"[grade] week {week}: final, but the box scores are not in yet; waits")
            continue
        actuals = {**actuals, **defense_actuals_from_cache(cache, season, week)}
        archive = read_archive(pin)
        built = archive_stamp(pin) or now
        grade = grade_archive(archive, actuals, observed={})
        shoot = shootout(archive, actuals)
        special = special_shootouts(archive, actuals)
        market = market_shootouts(archive, actuals)
        league = league_pwin(archive, actuals)
        d_agree, d_n = direction(grade)
        agree, n = grade.agreement()
        mk = market.get("skill") or {}
        print(f"[grade] week {week}: graded the board built {built.isoformat()}: "
              f"{sum(1 for c in grade.comparisons if c.status == 'graded')} comparison(s), "
              f"direction {d_agree}/{d_n}, endorsed {agree}/{n}"
              + (f", shoot-out {shoot['pairs']} pair(s)" if shoot and shoot.get("pairs") else "")
              + (f", {MARKET} on {mk['pairs']} pair(s)" if mk.get("pairs") else "")
              + (f", P(win) on {league['pwin_n']} league matchup(s)" if league and league.get("pwin_n")
                 else ""))
        if not args.no_save:
            rows = upsert(ledger_path, aggregate(grade, season, pin, built, shoot, special, league,
                                                 market))
    if rows:
        t = grading.report_card(rows, season).totals()
        print(f"[grade] season to date over {t['weeks']} graded week(s): "
              f"{direction_line(grading.one_per_week([r for r in rows if int(r['season']) == season]))}"
              f", endorsed advice "
              f"{t['agree']}/{t['scorable']}"
              + (f", roster MAE {t['mae']:.2f}" if t["mae"] is not None else ""))
    else:
        print("[grade] the ledger is empty; nothing graded yet")
    if carry is not None and ledger_path.is_file() and not args.no_save:
        carry.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ledger_path, carry)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--week", type=int, default=None)
    ap.add_argument("--season", type=int, default=None)
    ap.add_argument("--archives", type=Path, default=LEDGER / "decisions")
    ap.add_argument("--archive", type=Path, default=None, help="grade this file")
    ap.add_argument("--before", default=None, help="ISO time; latest archive before it")
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--actuals-record", type=Path)
    src.add_argument("--actuals-cache", type=Path, help="a season<YYYY> cache dir")
    src.add_argument("--actuals-nflverse", action="store_true",
                     help="score the week from nflverse directly (most complete)")
    ap.add_argument("--acted", action="append", default=[])
    ap.add_argument("--declined", action="append", default=[])
    ap.add_argument("--grades-dir", type=Path, default=GRADES_DIR)
    ap.add_argument("--no-save", action="store_true")
    ap.add_argument("--finished", action="store_true",
                    help="cloud mode: pin each week's board, grade every final, ungraded week "
                         "(needs --pins and --actuals-cache; prints counts only)")
    ap.add_argument("--pins", type=Path, default=None,
                    help="where --finished keeps one board per week")
    ap.add_argument("--carry-grades", type=Path, default=None,
                    help="a carry-store folder holding season<YYYY>.csv: merged in first, "
                         "written back after")
    args = ap.parse_args(argv)

    if args.finished:
        if args.pins is None:
            ap.error("--finished needs --pins")
        return run_finished(args)
    if args.week is None:
        ap.error("--week is required (or use --finished)")
    if not (args.actuals_record or args.actuals_cache or args.actuals_nflverse):
        ap.error("one of --actuals-record, --actuals-cache, --actuals-nflverse is required")

    if args.archive:
        blob = read_archive(args.archive)
        chosen = (archive_stamp(args.archive) or datetime.now(timezone.utc),
                  args.archive, blob)
        why = "given with --archive"
    else:
        season = args.season or datetime.now(timezone.utc).year
        archives = week_archives(args.archives, season, args.week)
        chosen, why = pick_archive(archives, before=_time(args.before) if args.before else None)
        if chosen is None:
            print(f"[grade] no week {args.week} archive under {args.archives} "
                  f"qualifies ({why}); {len(archives)} archive(s) for the week",
                  file=sys.stderr)
            return 2
    built, path, archive = chosen
    season = int(archive.get("season") or args.season or built.year)
    if args.actuals_record:
        actuals = actuals_from_record(args.actuals_record, args.week)
    elif args.actuals_cache:
        actuals = actuals_from_cache(args.actuals_cache, season, args.week)
    else:
        actuals = actuals_from_nflverse(season, args.week)
    if not actuals:
        print(f"[grade] no actual points for week {args.week} in the actuals source "
              f"(a record's usage block covers only its last 4 weeks)", file=sys.stderr)
        return 3
    observed = {**{k: ACTED for k in args.acted}, **{k: DECLINED for k in args.declined}}
    grade = grade_archive(archive, actuals, observed=observed)
    names = {str(p.get("sleeper_id")): str(p.get("name")) for p in archive.get("roster") or []}
    for up in archive.get("upgrades") or []:
        add = up.get("add") or {}
        names[str(add.get("sleeper_id"))] = str(add.get("name"))
    print(f"# Week {args.week} grade — archive {path.name} (built {built.isoformat()}; "
          f"{why})\n")
    d_agree, d_n = direction(grade)
    shoot = shootout(archive, actuals)
    print(grade.summary())
    ss, wv = direction(grade, "start_sit"), direction(grade, "waiver")
    print(f"projection direction, one counted comparison per slot (advice or not): "
          f"{d_agree}/{d_n} (start/sit {ss[0]}/{ss[1]}, waiver vs the displaced starter "
          f"{wv[0]}/{wv[1]})")
    if shoot and shoot.get("pairs"):
        print(f"shoot-out on {shoot['n']} players / {shoot['pairs']} start/sit pairs: "
              + ", ".join(f"{s} {shoot[f'{s}_pairwise']:.1%} (MAE {shoot[f'{s}_mae']:.2f})"
                          for s in shoot["systems"]) + "\n")
    else:
        print("shoot-out: this archive carries no pre-kickoff shadow projections\n")
    special = special_shootouts(archive, actuals)
    market = market_shootouts(archive, actuals)
    for g, res in market.items():
        if res.get("pairs"):
            print(f"{MARKET} (record-only) on the {res['n']} {'skill' if g == 'skill' else 'K'} "
                  f"player(s) / {res['pairs']} pairs it covers: "
                  + ", ".join(f"{s} {res[f'{s}_pairwise']:.1%}" for s in res["systems"]))
    league = league_pwin(archive, actuals)
    if league and league.get("pwin_n"):
        print(f"P(win) on {league['pwin_n']} league matchup(s): favourites given "
              f"{league['pwin_fav_stated']:.0%} on average won {league['pwin_fav_won']}; "
              f"Brier {league['pwin_brier']:.3f} (raw formula {league['pwin_raw_brier']:.3f}), "
              f"log loss {league['pwin_logloss']:.3f} ({league['pwin_raw_logloss']:.3f})")
    elif league is None:
        print("P(win): this board recorded no league matchups (boards before 2026-10-15)")
    for g, res in special.items():
        if res.get("pairs"):
            print(f"{g.upper()} shoot-out on {res['n']} / {res['pairs']} pairs: "
                  + ", ".join(f"{s} {res[f'{s}_pairwise']:.1%}" for s in res["systems"]))
    print("\n".join(render(grade, names)) + "\n")
    for n in grade.notes:
        print(f"- {n}")
    if not args.no_save:
        rows = upsert(args.grades_dir / f"season{season}.csv",
                      aggregate(grade, season, path, built, shoot, special, league, market))
        print(f"\n{season_line(rows)}")
        print(f"[grade] saved to {args.grades_dir / f'season{season}.csv'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
