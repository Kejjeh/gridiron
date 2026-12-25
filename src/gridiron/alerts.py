"""Proactive alerts: what the board just learned, pushed to the owner's phone.

Owner request 2026-11-29 (the week-11 miss: a lead back hurt in his game,
his backup claimed by another manager two days later, with nothing on the
owner's phone). Owner decisions: "Build both" (a comment on a public GitHub
issue, which GitHub mobile pushes, AND an ntfy.sh push when the Actions
secret GRIDIRON_NTFY_TOPIC is set); the alerts "dont need t be hidden".

Two halves, so the job that holds `issues: write` installs nothing:

* `build_alerts` (render job) turns the board's record plus two GET-only
  feeds (Sleeper's trending adds, ESPN's news) into `Alert`s. Every alert has
  a stable key; it names who to look at, where he is (free agent, waivers,
  held), a drop suggestion, and the deadline.
* `new_alerts` / `comment_body` / `GitHub` / `ntfy_request` (notify job):
  post only keys never posted before. The ledger IS the issue's comments
  (each carries its keys in a hidden marker), so a lost Actions cache never
  re-sends a week of alerts (rule #8: transitions only).

Nothing here is a move: no claim, no drop, no lineup change is submitted,
and every alert says to check the player's Sleeper card first. Standard
library only.
"""
from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterable, Mapping, Sequence

#: The issue every alert is a comment on (found by this exact title).
ISSUE_TITLE = "Gridiron alerts"
ISSUE_LABEL = "gridiron-alerts"
#: Hidden marker carrying a comment's alert keys (the dedupe ledger).
MARKER_RE = re.compile(r"<!--\s*gridiron-alert-keys:\s*(.*?)\s*-->", re.S)
#: The job's own identity: only its issue and its comments are the ledger.
BOT_LOGIN = "github-actions[bot]"
#: Pages of 100 comments read (the whole thread; a season is far below this).
LEDGER_PAGES = 50
#: Alerts in one comment, and in one ntfy push (the rest are summarised).
COMMENT_CAP = 40
NTFY_LINES = 6
#: A free agent in the league among Sleeper's top N trending adds (24 h)
#: alerts. Measured 2026-11-29: 6 of the top 10 and 26 of the top 50 were
#: free in this league. Owner decision pending (see the PR): 10.
TREND_TOP = 10
TREND_LOOKBACK_HOURS = 24
#: A player already sent as trending this recently is the same run of adds, not
#: a new one, whatever the board's week says. The week in his key turns over
#: early on Tuesday, so Monday night's trends were sent again hours later: 23 of
#: the 80 trending alerts of 2026-11-30 to 12-25 repeated a player within 72 h.
TREND_QUIET_HOURS = 72
TREND_POSITIONS = frozenset({"QB", "RB", "WR", "TE", "K", "DEF"})
#: A role opening alerts only when the vacated work is at least this many
#: times the position's minimum role (the board's `weight`:
#: vacated opportunities / `openings.VACANCY_MIN_OPPS`). On the 2026-11-29
#: board 1.25 kept 6 of 14 vacated roles (JAX RB 2.7, JAX WR 2.6, PIT QB 2.0,
#: SF QB 1.4, IND QB 1.4, LAC QB 1.35). Owner decision pending.
OPENING_MIN_WEIGHT = 1.25
#: alerts.json older than this is not posted (a stale render).
MAX_AGE_HOURS = 3.0

PRIORITY_HIGH, PRIORITY_DEFAULT, PRIORITY_LOW = 4, 3, 2


@dataclass(frozen=True)
class Alert:
    key: str                    # one ledger key, or several separated by spaces
    kind: str                   # risk | opening | volume | collapse | handcuff | notable | hole | trending | news | season
    title: str
    lines: tuple[str, ...]
    priority: int = PRIORITY_DEFAULT
    player_id: str = ""         # the player to look at (Sleeper id), when one

    def record(self) -> dict:
        d = asdict(self)
        d["lines"] = list(self.lines)
        return d

    @classmethod
    def from_record(cls, d: Mapping) -> "Alert":
        return cls(str(d["key"]), str(d["kind"]), str(d["title"]),
                   tuple(str(x) for x in d.get("lines") or ()),
                   int(d.get("priority") or PRIORITY_DEFAULT), str(d.get("player_id") or ""))


# -- build: record -> alerts ---------------------------------------------------

def _m(x) -> Mapping:
    return x if isinstance(x, Mapping) else {}


def drop_hint(record: Mapping) -> str:
    """The owner's bench player with the lowest rest-of-season line who is
    not protected from a drop (the board's `protected_from_drop`). A
    suggestion to check, never a drop."""
    protected = {str(_m(p).get("sleeper_id")) for p in record.get("protected_from_drop") or ()}
    ros = {str(_m(p).get("sleeper_id")): _m(p).get("ros")
           for p in _m(record.get("ros")).get("players") or ()}
    bench = []
    for p in record.get("roster") or ():
        p = _m(p)
        sid = str(p.get("sleeper_id") or "")
        if p.get("lineup") != "BENCH" or not sid or sid in protected:
            continue
        v = ros.get(sid)
        if isinstance(v, (int, float)) and v == v:          # a number, not NaN
            bench.append((float(v), str(p.get("name") or sid)))
    if not bench:
        return "drop: your call (no unprotected bench player has a ROS line)"
    v, name = min(bench)
    return f"drop to check: {name} (your lowest unprotected bench ROS line, {v:.1f} pts)"


#: A clock time as the board words it (`notable._t`): "Fri 25 Dec 18:00 UTC".
UTC_RE = re.compile(r"\b([A-Z][a-z]{2}) (\d{2}) ([A-Z][a-z]{2}) (\d{2}):(\d{2}) UTC\b")


def eastern(text: str, near: datetime | None) -> str:
    """`text` with the board's UTC clock times said in Eastern, like the waiver
    deadline beside them. The page re-states its times in the reader's own
    zone; a pushed comment cannot. The wording has no year: it is the one
    closest to `near` (when the board was built) in which that date falls on
    that weekday. A time that fits none stays as it is, still marked UTC."""
    if near is None:
        return text
    from zoneinfo import ZoneInfo

    def one(m: re.Match) -> str:
        fits = []
        for year in (near.year - 1, near.year, near.year + 1):
            try:
                t = datetime.strptime(f"{year} {m[2]} {m[3]} {m[4]}:{m[5]}",
                                      "%Y %d %b %H:%M").replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            if t.strftime("%a") == m[1]:
                fits.append(t)
        if not fits:
            return m[0]
        t = min(fits, key=lambda t: abs(t - near)).astimezone(ZoneInfo("America/New_York"))
        return f"{t:%a %d %b %I:%M %p} ET"
    return UTC_RE.sub(one, text)


def _built(record: Mapping) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(record.get("generated") or ""))
    except ValueError:
        return None
    return t if t.tzinfo else None


def _where(back: Mapping) -> str:
    h = back.get("holder")
    if h == "pool":
        return f"FREE in your league ({back.get('waiver')})"
    if h == "yours":
        return "on your roster"
    if h == "other":
        return "held by another manager"
    return "not in the snapshot: check his Sleeper card"


def build_alerts(record: Mapping, *, trending: Sequence[Mapping] | None = None,
                 news: Sequence["NewsItem"] | None = None,
                 deadline: str = "") -> list[Alert]:
    """Every alert the record supports right now (the notify job drops the
    ones already posted). `trending` is Sleeper's trending-add list in rank
    order ([{"player_id", "count"}]); `news` the matched ESPN items;
    `deadline` a sentence on the next waiver run."""
    out: list[Alert] = []
    season = record.get("season")
    week = record.get("week")
    watch = _m(record.get("watch"))
    drop = drop_hint(record)
    stale = bool(record.get("degraded"))
    warn = ("This build is DEGRADED (stale inputs): who is free is UNVERIFIED.",) if stale else ()
    tail = warn + tuple(x for x in (
        deadline, drop, "Check his Sleeper card before any claim.") if x)

    for r in watch.get("risk") or ():
        r = _m(r)
        b = _m(r.get("backup"))
        holder = r.get("holder")
        if holder == "other":
            continue                                 # nobody to claim
        st = _m(r.get("starter"))
        lines = [str(r.get("signal") or ""),
                 (f"Next in line: {b.get('name')} ({b.get('snap_pct')}% of snaps) — "
                  f"{r.get('waiver')}" if b else "Next in line: UNKNOWN")]
        if r.get("committee"):
            lines.append(str(r["committee"]))
        out.append(Alert(f"risk:{r.get('key')}:{holder}", "risk",
                         f"RB role at risk: {st.get('name')} ({r.get('team')})",
                         tuple(lines) + (tail if holder == "pool" else tail[-1:]),
                         PRIORITY_HIGH if holder == "pool" else PRIORITY_DEFAULT,
                         str(b.get("id") or "")))

    from gridiron.ids import nflverse_team
    openings: dict[tuple[str, str], list[Mapping]] = {}
    for w in watch.get("work") or ():
        w = _m(w)
        kind = str(w.get("kind") or "")
        if kind == "opening":
            # one alert per vacated role, not per pool player behind it
            if float(w.get("weight") or 0.0) >= OPENING_MIN_WEIGHT:
                openings.setdefault((str(w.get("team")), str(w.get("position"))), []).append(w)
        elif kind == "volume":
            out.append(Alert(f"volume:{w.get('id')}:s{season}", kind,
                             f"Starter volume, free agent: {w.get('name')} "
                             f"({w.get('position')} {w.get('team')})",
                             (str(w.get("why") or ""),) + tail, PRIORITY_DEFAULT,
                             str(w.get("id") or "")))
    for (team, pos), ws in sorted(openings.items()):
        # the next man up first: the board lists NEW rows above older ones, so
        # its order within one opening is not the depth chart's (stable, so a
        # record without `place` keeps its own order)
        ws = sorted(ws, key=lambda w: int(w.get("place") or 0))
        why = str(ws[0].get("why") or "")
        vacated = why.split(":", 1)[1].split(";", 1)[0].strip() if ":" in why else why
        names = "; ".join(f"{w.get('name')} ({str(w.get('why') or '').rsplit(';', 1)[-1].strip()})"
                          for w in ws)
        # one ledger key per absence behind the role, never the board's week:
        # a player still out next week is not news (rule #8), and a second one
        # out at the same role is
        role = f"opening:{team}:{pos}:s{season}"
        gone = _m(watch.get("vacated")).get(f"{nflverse_team(team)}:{pos}") or ()
        out.append(Alert(" ".join(f"{role}:{v}" for v in gone) or f"{role}w{week}", "opening",
                         f"Role opening at {team} {pos}: free agents behind it",
                         (vacated[:1].upper() + vacated[1:], f"Free in your league: {names}")
                         + tail, PRIORITY_HIGH, str(ws[0].get("id") or "")))

    for c in watch.get("collapses") or ():
        c = _m(c)
        st, b = _m(c.get("starter")), _m(c.get("backup"))
        lines = [f"{st.get('name')} played {c.get('last_snap_pct'):.0f}% of snaps in week "
                 f"{c.get('week')}, against {st.get('snap_pct'):.0f}% in the games before. "
                 f"The cause is not known from box scores: check his news."]
        if b:
            lines.append(f"Most snaps behind him that game: {b.get('name')} "
                         f"({b.get('snap_pct'):.0f}%) — {_where(b)}")
        if c.get("committee"):
            lines.append(str(c["committee"]))
        out.append(Alert(f"collapse:{c.get('key')}:{b.get('holder') or 'none'}", "collapse",
                         f"Workload fell by half: {st.get('name')} ({c.get('team')})",
                         tuple(lines) + (tail if b.get("holder") == "pool" else tail[-1:]),
                         PRIORITY_HIGH if b.get("holder") == "pool" else PRIORITY_DEFAULT,
                         str(b.get("id") or "")))

    for h in watch.get("handcuffs") or ():
        h = _m(h)
        st, b = _m(h.get("starter")), _m(h.get("backup"))
        if b.get("holder") != "pool":
            continue
        lines = [f"{b.get('name')} is next behind {st.get('name')} ({st.get('snap_pct'):.0f}% "
                 f"of snaps, {h.get('starter_opps')} opportunities a game); "
                 f"{b.get('name')} has {b.get('snap_pct'):.0f}%. Nothing is wrong yet: "
                 f"a stash, not a start."]
        if h.get("committee"):
            lines.append(str(h["committee"]))
        out.append(Alert(f"handcuff:s{season}:{b.get('id')}:{st.get('id')}", "handcuff",
                         f"Handcuff free: {b.get('name')} behind {st.get('name')} "
                         f"({h.get('team')})",
                         tuple(lines) + (str(b.get("waiver") or ""), drop), PRIORITY_LOW,
                         str(b.get("id") or "")))

    # the board's notable free agents that just changed (a league drop worth a
    # look, or a player who just entered the pool): the board already flags
    # them `alert` for 48 h; until 2026-12-04 they never reached the thread
    for n in watch.get("notable") or ():
        n = _m(n)
        if not n.get("alert"):
            continue
        when = str(n.get("dropped_at") or n.get("first_seen") or "")
        dropped = n.get("dropped_by") is not None
        out.append(Alert(f"notable:{n.get('id')}:{when}", "notable",
                         (f"Dropped in your league: " if dropped else "New free agent: ")
                         + f"{n.get('name')} ({n.get('position')} {n.get('team')})",
                         tuple(str(x) for x in (n.get("why") or ()) if x)
                         + tuple(str(x) for x in (n.get("status"), n.get("waiver")) if x)
                         + (drop, "Check his Sleeper card before any claim."),
                         PRIORITY_HIGH if dropped else PRIORITY_DEFAULT,
                         str(n.get("id") or "")))

    # a starter's bye ahead with nobody on the bench to cover it
    # (gridiron.holes): once per (starter, week), as soon as the board sees it
    from gridiron.holes import lineup_holes
    for h in lineup_holes(record)[0]:
        if h.open:
            out.append(Alert(f"hole:{h.starter_id}:s{season}w{h.week}", "hole",
                             f"Lineup hole in week {h.week}: {h.slot} ({h.starter} on bye)",
                             (h.describe(), drop,
                              "Planning only: that week's lineup is the board's call."),
                             PRIORITY_LOW, h.starter_id))

    pool = {str(_m(p).get("id")): _m(p) for p in _m(record.get("radar")).get("pool") or ()}
    for rank, t in enumerate(trending or (), 1):
        if rank > TREND_TOP:
            break
        sid = str(_m(t).get("player_id") or "")
        p = pool.get(sid)
        if p is None or str(p.get("position") or "") not in TREND_POSITIONS:
            continue
        out.append(Alert(f"trending:{sid}:s{season}w{week}", "trending",
                         f"Trending add #{rank}, free in your league: {p.get('name')} "
                         f"({p.get('position')} {p.get('team')})",
                         (f"{int(_m(t).get('count') or 0):,} Sleeper adds in the last "
                          f"{TREND_LOOKBACK_HOURS} h, across all leagues. Other managers are "
                          f"reacting to something: read his news before you bid.",) + tail,
                         PRIORITY_DEFAULT, sid))

    # the claim lines (deadline, drop, "before any claim") only when the news
    # names a free backup: with the owner's own player, or a backup somebody
    # holds, there is nobody to claim. Where a named backup is still rests on
    # the snapshot, so a stale board says so either way.
    for n in news or ():
        out.append(Alert(f"news:{n.article_id}", "news", f"Injury news: {n.headline}",
                         tuple(x for x in (n.description, n.where, n.url) if x)
                         + (tail if n.free_backup else warn if n.names_backup else ()),
                         PRIORITY_HIGH if n.free_backup else PRIORITY_DEFAULT, n.player_id))
    built = _built(record)
    return [replace(a, lines=tuple(eastern(x, built) for x in a.lines)) for a in out]


def season_over(record: Mapping, season_type: str, last_week: int) -> Alert | None:
    """One closing alert, in place of every other, once the league has no
    week left to win: the board's week is past `last_week` (the league's
    final), or Sleeper's state says the NFL is past its regular season (its week
    number then counts something else). Only the two words that mean "past" end
    a season: "pre" is the next one starting, and an empty or unknown word is
    not evidence, so the week alone decides."""
    if int(record.get("week") or 0) <= last_week and season_type not in ("post", "off"):
        return None
    return Alert(f"season-over:s{record.get('season')}", "season",
                 "Season over: Gridiron alerts are paused",
                 (f"Your league's last week was week {last_week}, so there is nobody left to "
                  f"claim, drop or start. This is the last alert of the season.",),
                 PRIORITY_LOW)


# -- ESPN news (GET-only, undocumented) ---------------------------------------

#: Words in an ESPN headline or description that mark an in-game or new
#: injury (lower case, matched as whole phrases).
NEWS_TRIGGERS = ("left the game", "won't return", "will not return", "ruled out",
                 "carted", "questionable to return", "doubtful to return",
                 "suffered", "injured reserve", "placed on ir", "out for the season",
                 "season-ending", "torn", "fracture", "mri", "concussion protocol",
                 "won't play", "will not play", "inactive", "injur", " to ir",
                 "on ir", "from ir", "out vs", "out against", "setback", "concussion",
                 "limps", "exits", "hobbled", "day-to-day", "week-to-week")
#: Whole words; "injur" is a stem (injury, injured, injuries), never inside a
#: word ("uninjured", "attorney" for "torn").
NEWS_RE = re.compile("|".join(
    rf"(?<![a-z]){re.escape(t.strip())}" + ("" if t.strip() == "injur" else r"(?![a-z])")
    for t in NEWS_TRIGGERS))


@dataclass(frozen=True)
class NewsItem:
    article_id: str
    headline: str
    description: str
    url: str
    player_id: str              # Sleeper id of the player the item tags
    where: str = ""             # e.g. "he is on your roster" / "next back: X (free)"
    free_backup: bool = False
    names_backup: bool = False


def parse_news(payload: Mapping, *, espn_to_sleeper: Mapping[str, str]) -> list[dict]:
    """Injury items from ESPN's news JSON: each article that tags an athlete
    whose ESPN id maps to a Sleeper id (the crosswalk; never a name match,
    rule #3) and whose headline or description carries a `NEWS_TRIGGERS`
    phrase. Returns dicts: id, headline, description, url, published,
    sleeper ids."""
    out = []
    for a in payload.get("articles") or ():
        a = _m(a)
        text = f"{a.get('headline') or ''} {a.get('description') or ''}".lower()
        if not NEWS_RE.search(text):
            continue
        # The FIRST athlete tag only: it is the story's subject (25 of 31
        # tagged items, 2026-11-29); later tags are players merely mentioned
        # (a starter's story also tags his backup and last week's opponent).
        sids = []
        for c in a.get("categories") or ():
            c = _m(c)
            aid = c.get("athleteId") or _m(c.get("athlete")).get("id")
            if c.get("type") == "athlete" and aid is not None:
                sid = espn_to_sleeper.get(str(aid))
                if sid:
                    sids.append(sid)
                break
        if not sids or a.get("id") is None:
            continue
        link = _m(_m(a.get("links")).get("web")).get("href") or ""
        out.append({"id": str(a["id"]), "headline": str(a.get("headline") or ""),
                    "description": str(a.get("description") or ""), "url": str(link),
                    "published": str(a.get("published") or ""), "sleeper_ids": sids})
    return out


def news_items(parsed: Iterable[Mapping], record: Mapping) -> list[NewsItem]:
    """Keep the injury items that matter to this league: a player on the
    owner's roster, or a starter on the board's handcuff map (his backup is
    named, and flagged when free; the owner's own starter names his too).
    Everything else is dropped silently."""
    mine = {str(_m(p).get("sleeper_id")) for p in record.get("roster") or ()}
    cuffs = {}
    for h in _m(record.get("watch")).get("handcuffs") or ():
        st = _m(_m(h).get("starter"))
        cuffs[str(st.get("id"))] = _m(_m(h).get("backup"))
    out = []
    for a in parsed:
        for sid in a.get("sleeper_ids") or ():
            if sid not in mine and sid not in cuffs:
                continue
            b = cuffs.get(sid)
            where = ["He is on your roster: check your lineup."] if sid in mine else []
            if b:
                where.append(f"Next back: {b.get('name')} — {_where(b)}")
            elif b is not None:
                where.append("Next back: UNKNOWN")
            out.append(NewsItem(a["id"], a["headline"], a["description"], a["url"], sid,
                                " ".join(where), bool(b) and b.get("holder") == "pool", bool(b)))
            break
    return out


# -- post: ledger, comment, ntfy, GitHub ---------------------------------------

def sent_keys(bodies: Iterable[str]) -> set[str]:
    out: set[str] = set()
    for b in bodies:
        for m in MARKER_RE.finditer(b or ""):
            out.update(k for k in m.group(1).split() if k)
    return out


#: An opening's ledger key: the absence, then the week of his last stat line.
ABSENCE_RE = re.compile(r"^(opening:.+:wk)(\d+)$")


def _posted(alert: Alert, sent: set[str]) -> bool:
    """Every key of the alert is in the ledger. An absence also counts as
    posted under the week before: a player ruled out right after a game is
    alerted before that game's box score lands and moves his last line on."""
    def one(key: str) -> bool:
        m = ABSENCE_RE.match(key)
        return key in sent or bool(m) and f"{m[1]}{int(m[2]) - 1}" in sent
    return all(one(k) for k in alert.key.split())


def new_alerts(alerts: Sequence[Alert], sent: set[str]) -> list[Alert]:
    seen, out = set(sent), []
    for a in sorted(alerts, key=lambda a: (-a.priority, a.kind, a.key)):
        if not _posted(a, seen):
            seen.update(a.key.split())
            out.append(a)
    return out


#: The build time in a comment's own first line (`comment_body`'s head), read
#: only from the very start so text from a feed can never supply one.
BUILT_RE = re.compile(r"\A\*\*\d+ new\*\* \(board built (\S+)\)\.")


def drop_running_trends(alerts: Sequence[Alert], bodies: Iterable[str],
                        now: datetime) -> list[Alert]:
    """`alerts` without a trending add for a player the ledger already sent as
    trending in the last `TREND_QUIET_HOURS`. Every other kind passes. A
    comment with no readable build time (the first-run baseline) holds nothing
    back: its keys still count in `sent_keys`."""
    recent: set[str] = set()
    for b in bodies:
        m = BUILT_RE.match(b or "")
        try:
            built = datetime.fromisoformat(m[1]) if m else None
        except ValueError:
            built = None
        if built is None or built.tzinfo is None \
                or now - built >= timedelta(hours=TREND_QUIET_HOURS):
            continue
        recent.update(k.split(":")[1] for k in sent_keys([b]) if k.startswith("trending:"))
    return [a for a in alerts if a.kind != "trending" or a.player_id not in recent]


def _md(text: str) -> str:
    """Comment text with no hidden markers or mentions smuggled in from a feed."""
    return text.replace("<!--", "&lt;!--").replace("@", "@​")


def comment_body(alerts: Sequence[Alert], *, built: str, run_url: str = "",
                 baseline: bool = False) -> str:
    shown = list(alerts[:COMMENT_CAP])
    if baseline and not alerts:
        return ("**Alerts are live.** Nothing to report at the first run; from now on each "
                "new alert is its own comment.\n<!-- gridiron-alert-keys:  -->")
    keys = " ".join(a.key for a in alerts)
    head = ("**Alerts are live.** These were already true at the first run, so none is "
            "news; from now on each new one is its own comment."
            if baseline else f"**{len(alerts)} new** (board built {built}).")
    parts = [head, ""]
    if baseline:
        parts.append("<details><summary>Already true at the first run</summary>\n")
    for a in shown:
        parts.append(f"- **{_md(a.title)}**")
        parts.extend(f"  - {_md(x)}" for x in a.lines if x)
    if len(alerts) > len(shown):
        parts.append(f"- …and {len(alerts) - len(shown)} more (in the run's alerts.json).")
    if baseline:
        parts.append("\n</details>")
    parts.append("")
    parts.append("Research, never a move: nothing is claimed or dropped for you."
                 + (f" [Run]({run_url})" if run_url else ""))
    parts.append(f"<!-- gridiron-alert-keys: {keys} -->")
    return "\n".join(parts)


def ntfy_request(topic: str, alerts: Sequence[Alert], *, click: str = "",
                 server: str = "https://ntfy.sh") -> urllib.request.Request:
    """One push for this run's new alerts (the most urgent first)."""
    top = max(a.priority for a in alerts)
    title = alerts[0].title if len(alerts) == 1 else f"{len(alerts)} new Gridiron alerts"
    body = []
    for a in alerts[:NTFY_LINES]:
        body.append(f"• {a.title}" if len(alerts) > 1 else "\n".join(a.lines[:3]))
    if len(alerts) > NTFY_LINES:
        body.append(f"…and {len(alerts) - NTFY_LINES} more on the Alerts issue")
    flat = " ".join(title.split())[:200]
    headers = {"Title": "=?UTF-8?B?" + base64.b64encode(flat.encode("utf-8")).decode() + "?=",
               "Priority": str(top), "Tags": "football"}
    if click:
        headers["Click"] = click
    return urllib.request.Request(f"{server}/{urllib.parse.quote(topic, safe='')}",
                                  data="\n".join(body).encode("utf-8"), headers=headers,
                                  method="POST")


Opener = Callable[[urllib.request.Request], object]


@dataclass
class GitHub:
    """The few REST calls the notify job makes, with the job's token."""

    repo: str
    token: str
    opener: Opener = field(default=lambda req: urllib.request.urlopen(req, timeout=20))
    api: str = "https://api.github.com"

    def _call(self, method: str, path: str, body: Mapping | None = None):
        req = urllib.request.Request(
            f"{self.api}{path}", method=method,
            data=None if body is None else json.dumps(body).encode("utf-8"),
            headers={"Authorization": f"Bearer {self.token}",
                     "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28",
                     "Content-Type": "application/json"})
        with self.opener(req) as resp:          # type: ignore[attr-defined]
            raw = resp.read()
        return json.loads(raw) if raw else None

    def find_issue(self) -> dict | None:
        """The open issue with the exact title that THIS job's identity
        opened (never matched on its label, which a person can remove)."""
        for page in range(1, 6):
            q = urllib.parse.urlencode({"state": "open", "creator": BOT_LOGIN,
                                        "per_page": 100, "page": page})
            rows = self._call("GET", f"/repos/{self.repo}/issues?{q}") or []
            for r in rows:
                if r.get("title") == ISSUE_TITLE and "pull_request" not in r \
                        and _m(r.get("user")).get("login") == BOT_LOGIN:
                    return r
            if len(rows) < 100:
                return None
        return None

    def create_issue(self) -> dict:
        return self._call("POST", f"/repos/{self.repo}/issues", {
            "title": ISSUE_TITLE, "labels": [ISSUE_LABEL],
            "body": ("The cloud board comments here when it learns something new: a lead "
                     "back's role at risk, a role opening, a workload collapse, a free "
                     "handcuff, a trending free agent, injury news on a player who matters "
                     "to you. Subscribe (Notifications → Custom → Comments, or just Watch) "
                     "and GitHub mobile pushes each one. Research, never a move.")})

    def comments(self, number: int) -> list[str]:
        """Every comment THIS job's identity wrote on the issue, oldest first.
        Read in full, so a season-long key never ages out of the ledger, and
        only the bot's, so nobody else's comment can add or hide a key."""
        out: list[str] = []
        for page in range(1, LEDGER_PAGES + 1):
            q = urllib.parse.urlencode({"per_page": 100, "page": page})
            rows = self._call("GET", f"/repos/{self.repo}/issues/{number}/comments?{q}") or []
            out.extend(str(r.get("body") or "") for r in rows
                       if _m(r.get("user")).get("login") == BOT_LOGIN)
            if len(rows) < 100:
                return out
        raise RuntimeError(f"the alerts issue has over {LEDGER_PAGES * 100} comments: open a "
                           f"new one (close #{number}); refusing to post from a partial ledger")

    def comment(self, number: int, body: str) -> dict:
        return self._call("POST", f"/repos/{self.repo}/issues/{number}/comments",
                          {"body": body})


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
