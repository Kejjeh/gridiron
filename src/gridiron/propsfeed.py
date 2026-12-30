"""The props feed: a consensus player-props projection, blended into the page.

Owner decision 2026-12-13 (docs/DECISIONS.md): serve the stack blended with
this projection for the playoffs (0.25 on props at first, 0.5 from the week-16
board: PROPS_BLEND_BACKTEST.md, "Weight revisited"), lifting the week-14 serving freeze and making
one named exception to "sanctioned APIs only" (MODEL_ROADMAP decision 4).
Evidence: docs/research/PROPS_BLEND_BACKTEST.md (the blend beats the served
stack on start/sit AND error in 2024, 2025 and 2026, on the mean scale too).

Source: public snapshot files of BettingPros consensus player props, kept in
a third party's public GitHub repository (no licence). This module reads them
at build time, three files a week, and never commits them. The files and the per-player numbers stay in
the gitignored cache; only the blended page number and the props number
behind it reach the public record.

The method (a published median-from-props method, rebuilt here and checked
against its author's own table to the cent, 2026-12-13):
  * P(over) = clamp(1 / decimal(consensus over price) / 1.0623, 0.05, 0.95);
  * anytime TD: Poisson rate with P(X >= 1) = P(yes);
  * receptions, pass TDs, interceptions: Poisson rate with
    P(X >= line + 0.5) = P(over);
  * yardage: a log-normal median, line / exp(sigma x z), z = Phi^-1(1 - P(over)),
    sigma^2 = ln(1 + 0.7^2);
  * a market whose price is garbled (yardage |price| > 250, other price
    < -600, or the line's own book far from consensus) is skipped, and one
    whose two sides sum past 1.12 is used only when nothing better exists;
  * a player needs every market his position needs (QB: TD, rush yards, pass
    TDs, pass yards, interceptions; RB: TD, rush yards, rec yards, receptions;
    WR/TE: TD, rec yards, receptions) and a total above 5 points.
Here the expected stats are scored by `gridiron.scoring.fantasy_points`
(rule #2) under the league's rules.

Ids (rule #3): each prop carries the player's FantasyPros id, joined to gsis
through the crosswalk's `fantasypros_id` column; a name never joins. An
unmatched id abstains and is counted.

Week: a file's name is not evidence of its week. On 2026-12-29 the source's
week-17 files held week 16's settled props, and the page blended them for 171
players. `this_weeks_props` keeps a prop only when its game (the two teams of
its event) is on the schedule for the week asked for.

Fail-safe: any fetch or parse failure writes nothing, and a missing, stale
(> MAX_AGE_HOURS) or other-week file means the page serves the stack alone
and says so. Never a partial blend.
"""
from __future__ import annotations

import csv
import json
import math
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from gridiron.ids import normalize_id, nflverse_team
from gridiron.league_config import DEFAULT_SCORING, ScoringRules
from gridiron.scoring import fantasy_points

NAME = "props_blend_v1"
#: "/2" since 2026-12-30: the props were checked against the week's schedule. A
#: feed file saved before that check has the old name and is not read.
SOURCE = "props_consensus/2"
FEED_FILE = "props_feed.json"
BASE = "https://raw.githubusercontent.com/seoularpro/OddsVis/main/BettingProsFiles/"
#: weight on the props number; the stack keeps 1 - WEIGHT. 0.5 was one of the
#: weights fixed before the 2026-12-13 test; it beats 0.25 on start/sit AND MAE in
#: 2024, 2025 and 2026 (PROPS_BLEND_BACKTEST.md, "Weight revisited", 2026-12-15).
WEIGHT = 0.5
#: a feed older than this is not served (the source refreshes about every 3 h)
MAX_AGE_HOURS = 12.0
#: reuse a feed younger than this instead of fetching again
REFRESH_HOURS = 1.0
VIG = 1.0623
CV = 0.7
MIN_POINTS = 5.0

MARKETS = {"anyTD": 78, "rushYds": 107, "recYds": 105, "recs": 104,
           "passTD": 102, "passYds": 103, "ints": 101}
YARDS = ("rushYds", "recYds", "passYds")
REQUIRED = {"QB": ("anyTD", "rushYds", "passTD", "passYds", "ints"),
            "RB": ("anyTD", "rushYds", "recYds", "recs"),
            "WR": ("anyTD", "recYds", "recs"),
            "TE": ("anyTD", "recYds", "recs")}

Fetch = Callable[[str], Any]


# ---------------------------------------------------------------- the maths

def _num(x: object) -> float:
    try:
        v = float(x)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return math.nan
    return v if math.isfinite(v) else math.nan


def decimal_odds(american: object) -> float:
    """American price -> decimal odds, rounded to cents as the source does."""
    o = _num(american)
    if math.isnan(o) or o == 0:
        return math.nan
    d = o / 100 + 1 if o > 0 else 100 / abs(o) + 1
    return round(d, 2)


def p_over(american: object) -> float:
    d = decimal_odds(american)
    if math.isnan(d) or d <= 1:
        return math.nan
    return min(0.95, max(0.05, 1 / d / VIG))


def poisson_rate(p: float, k: float) -> float:
    """The Poisson rate whose P(X >= k) is p (k rounded to a whole count)."""
    k = round(k)
    if math.isnan(p) or k < 1:
        return math.nan
    if p <= 0:
        return 0.0
    if p >= 1:
        return math.inf
    if k == 1:
        return -math.log(1 - p)

    def tail(lam: float) -> float:
        t, s = math.exp(-lam), 0.0
        for i in range(k):
            s += t
            t *= lam / (i + 1)
        return 1 - s
    lo, hi = 0.0, float(max(4 * k, 10))
    while tail(hi) < p:
        hi *= 2
    for _ in range(60):
        mid = (lo + hi) / 2
        if tail(mid) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def _inv_norm(e: float) -> float:
    """Acklam's rational approximation, the one the source uses."""
    t = (-39.69683028665376, 220.9460984245205, -275.9285104469687, 138.357751867269,
         -30.66479806614716, 2.506628277459239)
    n = (-54.47609879822406, 161.5858368580409, -155.6989798598866, 66.80131188771972,
         -13.28068155288572)
    a = (-.007784894002430293, -.3223964580411365, -2.400758277161838, -2.549732539343734,
         4.374664141464968, 2.938163982698783)
    r = (.007784695709041462, .3224671290700398, 2.445134137142996, 3.754408661907416)
    if e < .02425:
        s = math.sqrt(-2 * math.log(e))
        return ((((((a[0] * s + a[1]) * s + a[2]) * s + a[3]) * s + a[4]) * s + a[5])
                / ((((r[0] * s + r[1]) * s + r[2]) * s + r[3]) * s + 1))
    if e <= .97575:
        s = e - .5
        q = s * s
        return ((((((t[0] * q + t[1]) * q + t[2]) * q + t[3]) * q + t[4]) * q + t[5]) * s
                / (((((n[0] * q + n[1]) * q + n[2]) * q + n[3]) * q + n[4]) * q + 1))
    s = math.sqrt(-2 * math.log(1 - e))
    return -((((((a[0] * s + a[1]) * s + a[2]) * s + a[3]) * s + a[4]) * s + a[5])
             / ((((r[0] * s + r[1]) * s + r[2]) * s + r[3]) * s + 1))


def yardage_median(line: object, american: object) -> float:
    a = _num(line)
    if math.isnan(a) or a <= 0:
        return a
    p = p_over(american)
    if math.isnan(p):
        return a
    sigma = math.sqrt(math.log(1 + CV * CV))
    return a / math.exp(sigma * _inv_norm(1 - p))


def _garbled(prop: Mapping, market: str) -> bool:
    over = prop.get("over") or {}
    a = _num(over.get("consensus_odds"))
    if math.isnan(a) or a == 0:
        return True
    if market in YARDS:
        if abs(a) > 250:
            return True
    elif a < -600:
        return True
    own = _num(over.get("odds"))
    return (over.get("line") is not None
            and _num(over.get("line")) == _num(over.get("consensus_line"))
            and not math.isnan(own) and own != 0
            and abs(1 / decimal_odds(a) - 1 / decimal_odds(own)) > 0.2)


def _thin(prop: Mapping) -> bool:
    over, under = prop.get("over") or {}, prop.get("under") or {}
    a, r = _num(over.get("consensus_odds")), _num(under.get("consensus_odds"))
    return (over.get("consensus_line") is not None and under.get("consensus_line") is not None
            and _num(under.get("consensus_line")) == _num(over.get("consensus_line"))
            and not math.isnan(a) and a != 0 and not math.isnan(r) and r != 0
            and 1 / decimal_odds(a) + 1 / decimal_odds(r) > 1.12)


def _stat(market: str, prop: Mapping) -> float:
    """The expected (or median, for yardage) stat one market implies."""
    over = prop["over"]
    if market == "anyTD":
        return poisson_rate(p_over(over.get("consensus_odds")), 1)
    if market in YARDS:
        return yardage_median(over.get("consensus_line"), over.get("consensus_odds"))
    return poisson_rate(p_over(over.get("consensus_odds")), _num(over.get("consensus_line")) + .5)


def source_name(name: object) -> str:
    """The source's own name key (drop dots and one Jr/Sr), used ONLY to find
    the id the same source gave that name elsewhere in the same week."""
    n = str(name or "").replace(".", "")
    for suffix in (" jr", " sr"):
        i = n.lower().find(suffix)
        if i >= 0:
            n = n[:i] + n[i + len(suffix):]
    return n.strip()


def name_ids(*docs: Mapping | None) -> dict[str, str]:
    """source name -> FantasyPros id, from the props that carry both. A name
    seen with two ids is dropped (its offers then abstain)."""
    seen: dict[str, set[str]] = {}
    for doc in docs:
        if not isinstance(doc, Mapping):
            continue
        for p in doc.get("props") or []:
            if isinstance(p, Mapping) and _pid(p):
                seen.setdefault(source_name((p.get("participant") or {}).get("name")), set()).add(_pid(p))
    return {n: next(iter(i)) for n, i in seen.items() if n and len(i) == 1}


def _props(doc: Mapping | None, ids: Mapping[str, str] | None = None) -> list[dict]:
    """The snapshot's props, plus any `offers` not already there (as the
    source does). Offers carry a name and no id: the id is the one the same
    source gave that name in a prop this week (`name_ids`), else it abstains."""
    if not isinstance(doc, Mapping) or not isinstance(doc.get("props"), list):
        return []
    out = [p for p in doc["props"] if isinstance(p, Mapping)]
    seen = {(str(p.get("market_id")), _pid(p)) for p in out}
    for o in doc.get("offers") or []:
        if not isinstance(o, Mapping):
            continue
        pid = (ids or {}).get(source_name(o.get("name")), "")
        key = (str(o.get("market_id")), pid)
        if not pid or key in seen:
            continue
        seen.add(key)
        out.append({"market_id": o.get("market_id"),
                    "participant": {"id": pid, "player": {"position": o.get("position") or ""}},
                    "over": {"consensus_odds": o.get("odds"), "consensus_line": o.get("line")}})
    return out


def _pid(prop: Mapping) -> str:
    return normalize_id((prop.get("participant") or {}).get("id"))


def snapshot_stats(doc: Mapping | None, ids: Mapping[str, str] | None = None
                   ) -> tuple[dict, dict, dict]:
    """(market -> {fp id: stat}) for clean prices, the same for thin ones, and
    fp id -> position."""
    clean: dict[str, dict[str, float]] = {m: {} for m in MARKETS}
    thin: dict[str, dict[str, float]] = {m: {} for m in MARKETS}
    pos: dict[str, str] = {}
    for prop in _props(doc, ids):
        pid = _pid(prop)
        market = next((m for m, mid in MARKETS.items() if str(prop.get("market_id")) == str(mid)), None)
        if not pid or market is None:
            continue
        p = str(((prop.get("participant") or {}).get("player") or {}).get("position") or "").upper()
        if p in REQUIRED and (market == "anyTD" or pid not in pos):
            pos[pid] = p
        if _garbled(prop, market):
            continue
        v = _stat(market, prop)
        if math.isnan(v):
            continue
        (thin if _thin(prop) else clean)[market][pid] = v
    return clean, thin, pos


def project(first: Mapping | None, last: Mapping | None, carry: Mapping | None, *,
            rules: ScoringRules = DEFAULT_SCORING) -> tuple[dict[str, dict], Counter]:
    """fp id -> {"points", "position"} from one week's snapshots: the latest
    clean price per market (last, else carry, else first), thin prices only
    where no clean one exists. Counts why players were left out."""
    ids = name_ids(first, last, carry)
    c_first, t_first, pos = snapshot_stats(first, ids)
    c_carry, t_carry, p2 = snapshot_stats(carry, ids) if carry else ({}, {}, {})
    c_last, t_last, p3 = snapshot_stats(last, ids) if last else ({}, {}, {})
    for extra in (p2, p3):
        for k, v in extra.items():
            pos.setdefault(k, v)
    merged: dict[str, dict[str, float]] = {}
    for m in MARKETS:
        merged[m] = {**c_first.get(m, {}), **c_carry.get(m, {}), **c_last.get(m, {})}
        for src in (t_first, t_carry, t_last):
            for pid, v in src.get(m, {}).items():
                merged[m].setdefault(pid, v)
    out: dict[str, dict] = {}
    why: Counter = Counter()
    for pid in sorted({p for m in merged.values() for p in m}):
        position = pos.get(pid)
        if position not in REQUIRED:
            why["no skill position"] += 1
            continue
        if any(pid not in merged[m] for m in REQUIRED[position]):
            why["incomplete props"] += 1
            continue
        g = {m: merged[m].get(pid, 0.0) for m in MARKETS}
        td_col = "rushing_tds" if position in ("QB", "RB") else "receiving_tds"
        line = {"passing_yards": g["passYds"], "passing_tds": g["passTD"],
                "passing_interceptions": g["ints"], "rushing_yards": g["rushYds"],
                "receptions": g["recs"], "receiving_yards": g["recYds"], td_col: g["anyTD"]}
        pts = float(fantasy_points(line, rules))
        if not math.isfinite(pts) or pts <= MIN_POINTS:
            why["5 points or fewer"] += 1
            continue
        out[pid] = {"points": round(pts, 3), "position": position}
    return out, why


# ------------------------------------------------------- whose week is it?

#: team codes the source writes differently from nflverse, beyond Sleeper's.
_TEAMS = {"JAC": "JAX", "WSH": "WAS", "LVR": "LV", "ARZ": "ARI"}


def _team(code: object) -> str:
    t = nflverse_team(code)
    return _TEAMS.get(t, t)


def this_weeks_props(doc: Mapping | None, games: Iterable[Iterable[str]]) -> tuple[dict | None, int]:
    """(the snapshot with only this week's props, how many were left out).

    A prop names its event and its player's team; the event's two teams are the
    two its props name most, and the pair must be a game in `games` (this
    week's schedule). An event with one team, or none, is not proof and is left
    out. The `offers` carry a name and no event, so once any event turns out to
    be another week's they cannot be dated and all of them go."""
    if not isinstance(doc, Mapping) or not isinstance(doc.get("props"), list):
        return None, 0
    week = {frozenset(_team(t) for t in g) for g in games}
    props = [p for p in doc["props"] if isinstance(p, Mapping)]
    teams: dict[str, Counter] = {}
    for p in props:
        event = normalize_id(p.get("event_id"))
        team = _team(((p.get("participant") or {}).get("player") or {}).get("team"))
        if event and team:
            teams.setdefault(event, Counter())[team] += 1
    pair = {e: frozenset(t for t, _ in c.most_common(2)) for e, c in teams.items()}
    kept = [p for p in props if pair.get(normalize_id(p.get("event_id"))) in week]
    other_week = any(len(g) == 2 and g not in week for g in pair.values())
    out = {**doc, "props": kept}
    if other_week or not kept:
        out["offers"] = []
    return out, len(props) - len(kept)


# ------------------------------------------------------------ ids and fetch

def fantasypros_to_gsis(crosswalk_csv: Path) -> dict[str, str]:
    """fp id -> gsis id from the dynastyprocess crosswalk (one row per id; an
    fp id on two gsis ids is dropped, never guessed)."""
    seen: dict[str, set[str]] = {}
    with open(crosswalk_csv, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            fp, gid = normalize_id(row.get("fantasypros_id")), normalize_id(row.get("gsis_id"))
            if fp and gid:
                seen.setdefault(fp, set()).add(gid)
    return {fp: next(iter(g)) for fp, g in seen.items() if len(g) == 1}


def _text_fetch(url: str, *, timeout: int = 60) -> str | None:
    import urllib.error
    import urllib.request
    from gridiron.sleeper import USER_AGENT
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            return resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def fetch_week(season: int, week: int, *, fetch: Callable[[str], str | None] = _text_fetch
               ) -> tuple[dict | None, dict | None, dict | None, int]:
    """(first, last, carry, last index) snapshots for one week. Raises if the
    first snapshot is missing or unreadable: no file, no feed."""
    prefix = "" if int(season) == 2023 else str(int(season))

    def doc(name: str) -> dict | None:
        text = fetch(BASE + prefix + name)
        if text is None:
            return None
        blob = json.loads(text)
        return blob if isinstance(blob, dict) else None
    first = doc(f"week{week}0")
    if not first or not isinstance(first.get("props"), list):
        raise RuntimeError(f"no props snapshot for {season} week {week}")
    idx_text = fetch(BASE + prefix + f"lastIndex{week}.txt")
    last_index = int(idx_text.strip()) if idx_text and idx_text.strip().isdigit() else 0
    last = None
    for k in range(last_index, 0, -1):
        last = doc(f"week{week}{k}")
        if last:
            last_index = k
            break
    carry = doc(f"carry{week}.json")
    return first, last, carry, last_index


def build_feed(season: int, week: int, crosswalk_csv: Path, games: Iterable[Iterable[str]], *,
               now: datetime | None = None,
               fetch: Callable[[str], str | None] = _text_fetch,
               rules: ScoringRules = DEFAULT_SCORING) -> dict:
    """One week's feed, keyed by gsis id. `games` is the (away, home) pairs the
    schedule has for that week. Raises when nothing could be projected, which
    includes files that hold only another week's games."""
    games = [tuple(g) for g in games]
    if not games:
        raise RuntimeError(f"no schedule for {season} week {week}, so the props cannot be dated")
    first, last, carry, last_index = fetch_week(season, week, fetch=fetch)
    checked = [this_weeks_props(doc, games) for doc in (first, last, carry)]
    if not any(doc and doc["props"] for doc, _ in checked):
        raise RuntimeError(f"the source's week-{week} files hold no week-{week} game "
                           f"({checked[0][1]} props for other games)")
    (first, _), (last, _), (carry, _) = checked
    by_fp, why = project(first, last, carry, rules=rules)
    if any(n for _, n in checked):
        why["props not for this week's games (all files)"] = sum(n for _, n in checked)
    fp2g = fantasypros_to_gsis(crosswalk_csv)
    players: dict[str, dict] = {}
    for fp, v in by_fp.items():
        gid = fp2g.get(fp)
        if not gid:
            why["fantasypros id not in the crosswalk"] += 1
            continue
        players[gid] = v
    if not players:
        raise RuntimeError(f"props feed projected nobody for {season} week {week}")
    stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    snap = (carry or {}).get("fetched_at") if isinstance(carry, Mapping) else None
    return {"source": SOURCE, "season": int(season), "week": int(week),
            "fetched_at": stamp.isoformat(timespec="seconds"),
            "snapshot_at": snap if isinstance(snap, str) else None,
            "last_index": last_index, "left_out": dict(sorted(why.items())),
            "players": players}


def write_feed(directory: Path, blob: Mapping[str, object]) -> Path:
    path = Path(directory) / FEED_FILE
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(json.dumps(blob), encoding="utf-8")
    tmp.replace(path)
    return path


def read_feed(directory: Path, *, season: int, week: int) -> dict | None:
    """The feed for exactly this season and week, validated, or None."""
    try:
        blob = json.loads((Path(directory) / FEED_FILE).read_text(encoding="utf-8"))
        fetched = datetime.fromisoformat(str(blob["fetched_at"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if blob.get("source") != SOURCE or int(blob.get("season") or 0) != int(season) \
            or int(blob.get("week") or 0) != int(week) or fetched.tzinfo is None \
            or not isinstance(blob.get("players"), Mapping):
        return None
    players = {}
    for gid, v in blob["players"].items():
        pts = _num(v.get("points")) if isinstance(v, Mapping) else math.nan
        if normalize_id(gid) and not math.isnan(pts):
            players[normalize_id(gid)] = pts
    blob["players"] = players
    blob["fetched_at_dt"] = fetched
    return blob


def is_fresh(directory: Path, *, season: int, week: int, now: datetime,
             hours: float = REFRESH_HOURS) -> bool:
    blob = read_feed(directory, season=season, week=week)
    return blob is not None and now - blob["fetched_at_dt"] < timedelta(hours=hours)


def usable(feed: Mapping[str, object] | None, now: datetime) -> bool:
    """A feed the page may blend: present and fetched within MAX_AGE_HOURS."""
    if not feed:
        return False
    fetched = feed.get("fetched_at_dt")
    return isinstance(fetched, datetime) and timedelta(0) <= now - fetched <= timedelta(hours=MAX_AGE_HOURS)


def props_number(feed: Mapping[str, object] | None, gsis_id: str, now: datetime) -> float | None:
    if not usable(feed, now):
        return None
    v = (feed.get("players") or {}).get(normalize_id(gsis_id))  # type: ignore[union-attr]
    return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else None


def blend(stack_mean: float, props: float) -> float:
    return (1 - WEIGHT) * float(stack_mean) + WEIGHT * float(props)


def status_note(feed: Mapping[str, object] | None, blended: int, now: datetime) -> str:
    if not feed:
        return f"; {NAME} OFF: no props feed for this week (the stack alone is served)"
    if not usable(feed, now):
        return (f"; {NAME} OFF: the props feed is older than {MAX_AGE_HOURS:g} h "
                f"(the stack alone is served)")
    return (f"; {NAME}: {int((1 - WEIGHT) * 100)}% stack + {int(WEIGHT * 100)}% consensus-props "
            f"projection for {blended} player(s) the props cover")

