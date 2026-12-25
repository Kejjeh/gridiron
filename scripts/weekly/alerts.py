"""Proactive alerts (`gridiron.alerts`): build in the render job, post in the
notify job.

    # render job (after the dashboard): record + GET-only feeds -> alerts.json
    PYTHONPATH=src python scripts/weekly/alerts.py build --fetch

    # notify job (issues: write; standard library only, installs nothing)
    PYTHONPATH=src python scripts/weekly/alerts.py post --alerts <alerts.json>

    # health: which channels would deliver, without sending anything
    PYTHONPATH=src python scripts/weekly/alerts.py status

    # the test route: one test message through every configured channel
    PYTHONPATH=src python scripts/weekly/alerts.py post --test

`post` reads GITHUB_TOKEN and GITHUB_REPOSITORY (set by Actions), and the
ntfy topic from GRIDIRON_NTFY_TOPIC (an Actions secret; locally `.env`, read
through `gridiron.config` when it is importable). The topic is never printed.
Nothing here submits a claim, a drop or a lineup.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from gridiron import alerts as al
from gridiron.paths import DATA

DEFAULT_RECORD = DATA / "outputs/dashboard/dashboard_latest.json"
DEFAULT_OUT = DATA / "outputs/dashboard/alerts.json"
TRENDING_URL = ("https://api.sleeper.app/v1/players/nfl/trending/add"
                f"?lookback_hours={al.TREND_LOOKBACK_HOURS}&limit=25")
NEWS_URL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/news?limit=50"
UA = {"User-Agent": "gridiron-board (read-only)"}


def _get_json(url: str, timeout: float = 10.0):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _espn_to_sleeper(season: int | None) -> dict[str, str]:
    """ESPN id -> Sleeper id from the ONE crosswalk the board used (rule #3).
    An ESPN id that maps to two Sleeper ids is dropped, never guessed."""
    try:
        from gridiron import ingest as ing
        from gridiron.ids import normalize_id
        man = ing.Manifest.load(ing.season_cache(season, None), season)
        path = man.file("crosswalk")
        if not path:
            return {}
        seen: dict[str, set[str]] = {}
        with open(path, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                e, s_ = normalize_id(r.get("espn_id")), normalize_id(r.get("sleeper_id"))
                if e and s_ and e != "NA" and s_ != "NA":
                    seen.setdefault(e, set()).add(s_)
    except Exception:  # noqa: BLE001 — no crosswalk: news is skipped, said in notes
        return {}
    return {e: next(iter(v)) for e, v in seen.items() if len(v) == 1}


def _season_type(season: int | None) -> str:
    """Sleeper's `season_type` in the cached league snapshot ("" when it
    cannot be read: unknown, never "over")."""
    try:
        from gridiron import ingest as ing
        man = ing.Manifest.load(ing.season_cache(season, None), season)
        snap = man.read_json("sleeper_league") or {}
        return str((snap.get("state") or {}).get("season_type") or "")
    except Exception:  # noqa: BLE001 — no snapshot: the week alone decides
        return ""


def _deadline(now: datetime) -> str:
    from zoneinfo import ZoneInfo
    from gridiron.notable import next_waiver_run
    run = next_waiver_run(now).astimezone(ZoneInfo("America/New_York"))
    return (f"Deadline: claims process {run:%a %b %d %I:%M %p} ET; a player Sleeper shows "
            f"as FREE AGENT can be added now.")


def cmd_build(args) -> int:
    now = datetime.now(timezone.utc)
    record = json.loads(Path(args.record).read_text(encoding="utf-8"))
    notes: list[str] = []
    trending = news = None
    sources: dict[str, dict] = {}
    from gridiron.ros import HORIZON_END
    over = al.season_over(record, _season_type(record.get("season")), HORIZON_END)
    if over:
        notes.append("the league's season is over: no feed read, no other alert built")
    elif args.fetch:
        try:
            trending = _get_json(TRENDING_URL)
            sources["sleeper_trending_add"] = {"fetched": now.isoformat(), "rows": len(trending)}
        except (urllib.error.URLError, OSError, ValueError) as exc:
            notes.append(f"Sleeper trending adds not fetched ({type(exc).__name__}): no "
                         f"trending alerts this run")
        xwalk = _espn_to_sleeper(record.get("season"))
        if not xwalk:
            notes.append("no ESPN-to-Sleeper crosswalk in the cache: no news alerts this run")
        else:
            try:
                parsed = al.parse_news(_get_json(NEWS_URL), espn_to_sleeper=xwalk)
                news = al.news_items(parsed, record)
                sources["espn_news"] = {"fetched": now.isoformat(), "injury_items": len(parsed),
                                        "kept": len(news)}
            except (urllib.error.URLError, OSError, ValueError) as exc:
                notes.append(f"ESPN news not fetched ({type(exc).__name__}): no news alerts "
                             f"this run")
    alerts = [over] if over else al.build_alerts(record, trending=trending, news=news,
                                                 deadline=_deadline(now))
    out = {"generated": now.isoformat(), "record_generated": record.get("generated"),
           "season": record.get("season"), "week": record.get("week"),
           "sources": sources, "notes": notes, "alerts": [a.record() for a in alerts]}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=1), encoding="utf-8")
    kinds: dict[str, int] = {}
    for a in alerts:
        kinds[a.kind] = kinds.get(a.kind, 0) + 1
    print(f"[alerts] {len(alerts)} candidate alerts {kinds}; notes: {notes or 'none'}")
    return 0


def _ntfy_topic() -> str:
    try:
        from gridiron.config import get_settings
        topic = get_settings().ntfy_topic
    except Exception:  # noqa: BLE001 — the notify job has no pydantic: read the env
        topic = None
    return (topic or os.environ.get("GRIDIRON_NTFY_TOPIC") or "").strip()


def _channels() -> dict[str, str]:
    """channel -> "" when ready, else what is missing (the health route)."""
    gh = "" if os.environ.get("GITHUB_TOKEN") and os.environ.get("GITHUB_REPOSITORY") else \
        "GITHUB_TOKEN and GITHUB_REPOSITORY (set by Actions in the notify job)"
    nt = "" if _ntfy_topic() else "the Actions secret GRIDIRON_NTFY_TOPIC"
    return {"github_issue": gh, "ntfy": nt}


def cmd_status(args) -> int:
    for ch, missing in _channels().items():
        print(f"[alerts] {ch}: {'READY' if not missing else 'OFF — needs ' + missing}")
    return 0


def _send_ntfy(topic: str, alerts, click: str) -> str:
    try:
        with urllib.request.urlopen(al.ntfy_request(topic, alerts, click=click),
                                    timeout=15) as resp:
            return f"ntfy: sent (HTTP {resp.status})"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return f"ntfy: FAILED ({type(exc).__name__})"


def cmd_post(args) -> int:
    ch = _channels()
    if ch["github_issue"]:
        print(f"[alerts] REFUSING: needs {ch['github_issue']}", file=sys.stderr)
        return 2
    data: dict = {}
    if not args.test:
        # a stale render is refused before any call to GitHub
        data = json.loads(Path(args.alerts).read_text(encoding="utf-8"))
        built = datetime.fromisoformat(str(data["generated"]))
        if datetime.now(timezone.utc) - built > timedelta(hours=al.MAX_AGE_HOURS):
            print(f"[alerts] REFUSING: alerts.json built {built.isoformat()} is older than "
                  f"{al.MAX_AGE_HOURS} h", file=sys.stderr)
            return 2
    gh = al.GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    issue = gh.find_issue() or gh.create_issue()
    number, click = int(issue["number"]), str(issue.get("html_url") or "")
    run_url = ""
    if os.environ.get("GITHUB_RUN_ID"):
        run_url = (f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/"
                   f"{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}")
    topic = _ntfy_topic()

    if args.test:
        now = datetime.now(timezone.utc)
        test = [al.Alert("test", "test", "Gridiron alert test",
                         (f"Sent {now:%Y-%m-%d %H:%M} UTC by a manual test run. If this "
                          f"reached your phone, delivery works.",), al.PRIORITY_DEFAULT)]
        body = al.comment_body(test, built=now.isoformat(), run_url=run_url).replace(
            "<!-- gridiron-alert-keys: test -->", "")
        gh.comment(number, body)
        print(f"[alerts] test comment posted on issue #{number}")
        print("[alerts] " + (_send_ntfy(topic, test, click) if topic else
                             "ntfy: OFF (no GRIDIRON_NTFY_TOPIC secret)"))
        return 0

    alerts =[al.Alert.from_record(a) for a in data.get("alerts") or ()]
    history = gh.comments(number)
    sent = al.sent_keys(history)
    baseline = not sent and not any("gridiron-alert-keys" in b for b in history)
    unsent = al.new_alerts(alerts, sent)
    fresh = al.drop_running_trends(unsent, history, datetime.now(timezone.utc))
    if len(fresh) < len(unsent):
        print(f"[alerts] {len(unsent) - len(fresh)} trending add(s) held: the same player was "
              f"sent within {al.TREND_QUIET_HOURS} h")
    if baseline and not fresh:
        gh.comment(number, al.comment_body([], built="", baseline=True))
        print(f"[alerts] posted an empty baseline on issue #{number}")
        return 0
    if not fresh:
        print(f"[alerts] nothing new ({len(alerts)} candidates, all posted before or held)")
        return 0
    gh.comment(number, al.comment_body(fresh, built=str(data.get("record_generated")),
                                       run_url=run_url, baseline=baseline))
    print(f"[alerts] posted {len(fresh)} {'(baseline) ' if baseline else ''}on issue #{number}")
    if topic:
        push = fresh if not baseline else [al.Alert(
            "baseline", "baseline", "Gridiron alerts are live",
            (f"{len(fresh)} things were already true; new ones push from now on.",),
            al.PRIORITY_LOW)]
        print("[alerts] " + _send_ntfy(topic, push, click))
    else:
        print("[alerts] ntfy: OFF (no GRIDIRON_NTFY_TOPIC secret)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--record", default=str(DEFAULT_RECORD))
    b.add_argument("--out", default=str(DEFAULT_OUT))
    b.add_argument("--fetch", action="store_true",
                   help="GET Sleeper's trending adds and ESPN's news (read-only)")
    p = sub.add_parser("post")
    p.add_argument("--alerts", default=str(DEFAULT_OUT))
    p.add_argument("--test", action="store_true", help="send one test message and stop")
    sub.add_parser("status")
    args = ap.parse_args(argv)
    return {"build": cmd_build, "post": cmd_post, "status": cmd_status}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
