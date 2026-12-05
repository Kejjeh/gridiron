"""The public site package: what GitHub Pages is allowed to receive.

The owner authorised publishing the repository AND the personalised pages
(2026-09-21, docs/DECISIONS.md). That authorisation covers two rendered HTML
files and, since the owner asked for a home-screen app (2026-11-20), a web
app manifest and its icons: committed static files with no data in them;
and, since 2026-12-05, one small JSON feed built from an allowlist of the
board's fields (below). Nothing else, so the boundary is an allowlist of
exact filenames rather than a glob: the JSON decision record itself, a cache file, an archive file or
a stray screenshot next to the pages is refused by name, never uploaded by
accident. Credentials were never in the render path (rule #9) and the scan
below is the tripwire that says so on every build.

Three properties, each held by `build_site` and pinned in
tests/test_publication.py:

  * Both pages or nothing. A site with a board and no Game Day page, or the
    reverse, is not deployed: the package step fails, no Pages artifact is
    uploaded, the deploy job is skipped, and the LAST GOOD site stays up. A
    half-site would be a broken navigation on the owner's phone; an older
    complete site is a dated one, which the pages themselves say.
  * Bytes are copied verbatim. The pages carry their own "generated" stamp
    and every input's as-of; the packager never touches them, so nothing is
    restamped to look fresher than the build that made it.
  * One data file, optional. The owner allowed one JSON file for
    nfl-gamezone (2026-12-05, issue #45 item 2): `gamezone.json`, built by
    `feed_from_record` from the board's own record through a field allowlist
    - only what the board page already shows (the Action Desk, the IR-slot
    trap, the inputs' as-of lines) and never the league id, the roster or any
    model internals. It is optional in both directions: a missing, unreadable
    or forbidden-string record leaves it out and says why, and the two pages
    still deploy. It can never cost the site.
  * The root opens Game Day. `index.html` is a small redirect page (with a
    plain link for a browser that will not follow a meta refresh) to
    `gameday_latest.html`; the two pages already link to each other by
    relative name, so the project path `/gridiron/` works without a base tag.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

#: The pages the site may contain, by exact filename, and nothing else.
#: Both are required. Their names are the names the renderers write, so the
#: cross-links inside them resolve on the site as they do in the artifact.
GAMEDAY_PAGE = "gameday_latest.html"
BOARD_PAGE = "dashboard_latest.html"
REQUIRED_PAGES: tuple[str, ...] = (GAMEDAY_PAGE, BOARD_PAGE)

#: The root document, written by the packager.
INDEX_PAGE = "index.html"

#: The home-screen app files, committed under `site_assets/` and copied by
#: exact name like the pages. Flat names: the site holds no directories.
ASSETS_DIR = Path(__file__).resolve().parent / "site_assets"
STATIC_FILES: tuple[str, ...] = ("app.webmanifest", "icon-192.png", "icon-512.png",
                                 "apple-touch-icon.png")

#: Everything a finished site directory must hold. A test asserts the built
#: directory equals this set exactly (plus the feed when it was built).
SITE_FILES: frozenset[str] = frozenset((INDEX_PAGE, *REQUIRED_PAGES, *STATIC_FILES))

#: The one data file (see the module docstring), read from the board record
#: the renderer writes beside the page. Optional: never required, never a
#: reason to refuse the site.
FEED_FILE = "gamezone.json"
FEED_SOURCE = "dashboard_latest.json"
FEED_SCHEMA = "gridiron.gamezone/1"
OPTIONAL_FILES: frozenset[str] = frozenset((FEED_FILE,))

#: The feed's fields, by name. Anything not listed here is not published,
#: however the record grows: the allowlist is the boundary, not a filter of
#: known-bad keys.
FEED_TOP: tuple[str, ...] = ("generated", "season", "week", "phase", "degraded")
FEED_ACTION: tuple[str, ...] = ("kind", "status", "urgency", "title", "body", "deadline",
                                "deadline_note", "player_ids", "slot")
FEED_IR_TRAP: tuple[str, ...] = ("id", "name", "tag", "deadline", "locked", "text")

#: Strings that must not appear in any published byte. The first group is
#: the credential surface (rule #9: every secret is a GRIDIRON_-prefixed
#: environment variable read from .env); the second is the private-tree
#: surface (paths and cache filenames a page has no reason to mention).
#: Matching is case-sensitive on purpose — these are exact spellings.
FORBIDDEN_SUBSTRINGS: tuple[str, ...] = (
    "GRIDIRON_API", "GRIDIRON_TOKEN", "GRIDIRON_SECRET", "GRIDIRON_PASSWORD",
    "Authorization:", "Bearer ", "ghp_", "github_pat_",
    ".env", "data/research/cache", "data/outputs/", "data/ledger/",
    "sleeper_league_", "sync_state.json", "manifest.json", ".carry/",
)

#: A meta-refresh page: the root URL lands on Game Day without JavaScript.
#: The link is the fallback for a browser (or a reader) that will not follow
#: the refresh. Nothing here is dated; the page it opens is.
INDEX_HTML = (
    "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
    "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
    "<link rel=\"manifest\" href=\"app.webmanifest\">"
    "<link rel=\"apple-touch-icon\" href=\"apple-touch-icon.png\">"
    f"<meta http-equiv=\"refresh\" content=\"0; url={GAMEDAY_PAGE}\">"
    "<meta name=\"robots\" content=\"noindex\">"
    "<title>gridiron</title></head><body>"
    f"<p><a href=\"{GAMEDAY_PAGE}\">Game Day</a> · <a href=\"{BOARD_PAGE}\">pregame board</a></p>"
    "</body></html>\n"
)

_LINK = re.compile(r"href=\"([^\"]+)\"")


class PublicationError(RuntimeError):
    """The package cannot be built; nothing was written to the site dir."""


@dataclass(frozen=True)
class SiteBuild:
    site: Path
    files: tuple[str, ...]
    sizes: dict[str, int] = field(default_factory=dict)
    notes: tuple[str, ...] = ()

    def lines(self) -> list[str]:
        return ([f"{name}  {self.sizes[name]} bytes" for name in self.files]
                + [f"note: {n}" for n in self.notes])


def _pick(row: object, keys: tuple[str, ...]) -> dict:
    if not isinstance(row, dict):
        raise ValueError(f"expected an object, got {type(row).__name__}")
    return {k: row.get(k) for k in keys}


def feed_from_record(record: object) -> dict:
    """The public feed for nfl-gamezone, from the board's record.

    Only the allowlisted fields, so nothing reaches the site that the board
    page does not already show. A record without `generated` or `week` is
    refused (ValueError): a feed that cannot say when and for which week it
    was built must not be read as current.
    """
    if not isinstance(record, dict):
        raise ValueError("record is not an object")
    if not record.get("generated") or not isinstance(record.get("week"), int):
        raise ValueError("record has no generated time or week")
    actions = record.get("actions")
    traps = record.get("ir_traps")
    sources = record.get("sources")
    if not isinstance(actions, list) or not isinstance(traps, list):
        raise ValueError("record has no actions or ir_traps list")
    feed = {"schema": FEED_SCHEMA, **_pick(record, FEED_TOP), "board": BOARD_PAGE,
            "sources": [str(s) for s in sources] if isinstance(sources, list) else None,
            "actions": [_pick(a, FEED_ACTION) for a in actions],
            "ir_traps": [_pick(t, FEED_IR_TRAP) for t in traps],
            "ir_tags_as_of": record.get("ir_tags_as_of")}
    return feed


def _feed_bytes(source: Path) -> tuple[bytes | None, str | None]:
    """(bytes, None) when the feed can be published, else (None, why not)."""
    path = source / FEED_SOURCE
    if not path.is_file():
        return None, f"{FEED_FILE} left out: no {FEED_SOURCE} beside the pages"
    try:
        feed = feed_from_record(json.loads(path.read_text("utf-8")))
    except (ValueError, json.JSONDecodeError) as e:
        return None, f"{FEED_FILE} left out: {e}"
    data = (json.dumps(feed, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
    hits = scan_bytes(FEED_FILE, data)
    if hits:
        return None, f"{FEED_FILE} left out: " + "; ".join(hits)
    return data, None


def _check_pages(source: Path) -> list[str]:
    """Every reason the source directory cannot be published, or []."""
    problems: list[str] = []
    for name in REQUIRED_PAGES:
        p = source / name
        if not p.is_file():
            problems.append(f"missing required page: {name}")
            continue
        if p.stat().st_size == 0:
            problems.append(f"required page is empty: {name}")
    for name in STATIC_FILES:
        if not (ASSETS_DIR / name).is_file():
            problems.append(f"missing site asset: {name}")
    return problems


def scan_bytes(name: str, data: bytes) -> list[str]:
    """Forbidden spellings found in one file, as 'name: needle' lines."""
    hits: list[str] = []
    for needle in FORBIDDEN_SUBSTRINGS:
        if needle.encode("utf-8") in data:
            hits.append(f"{name}: contains {needle!r}")
    return hits


def _links_resolve(name: str, data: bytes) -> list[str]:
    """Relative links inside a page must point at another allowlisted file.

    The pages link to each other by bare filename; an absolute path would
    break under the project prefix and an unlisted target would 404. External
    links (scheme) are left alone: they are the page's own business.
    """
    bad: list[str] = []
    text = data.decode("utf-8", "replace")
    for target in _LINK.findall(text):
        if "://" in target or target.startswith(("#", "mailto:")):
            continue
        base = target.split("#", 1)[0].split("?", 1)[0]
        if base and base not in SITE_FILES:
            bad.append(f"{name}: link to {target!r} is not an allowlisted page")
        if target.startswith("/"):
            bad.append(f"{name}: absolute link {target!r} breaks under a project path")
    return bad


def build_site(source: Path, site: Path) -> SiteBuild:
    """Copy the two allowlisted pages and the home-screen assets verbatim into
    `site` and write the index.

    All checks run BEFORE anything is written; on any failure `site` is left
    exactly as it was (absent or holding the previous package), so a failed
    build can never be uploaded as a partial one. An existing `site` is
    replaced whole, never merged: a file left over from an earlier package
    would otherwise ride along outside the allowlist.
    """
    problems = _check_pages(source)
    if problems:
        raise PublicationError("; ".join(problems))
    payload: dict[str, bytes] = {}
    for name in REQUIRED_PAGES:
        payload[name] = (source / name).read_bytes()
    payload[INDEX_PAGE] = INDEX_HTML.encode("utf-8")
    for name in STATIC_FILES:
        payload[name] = (ASSETS_DIR / name).read_bytes()
    hits: list[str] = []
    for name, data in payload.items():
        hits.extend(scan_bytes(name, data))
        hits.extend(_links_resolve(name, data))
    if hits:
        raise PublicationError("refusing to package: " + "; ".join(hits))
    # The feed is checked after the pages and can only be left out, never
    # refuse them: the site is what the owner reads on the phone.
    notes: list[str] = []
    feed, why = _feed_bytes(source)
    if feed is not None:
        payload[FEED_FILE] = feed
    else:
        notes.append(str(why))

    if site.exists():
        for child in site.iterdir():
            if child.is_dir():
                raise PublicationError(f"site dir holds a directory, not replacing it: {child.name}")
            child.unlink()
    site.mkdir(parents=True, exist_ok=True)
    for name, data in payload.items():
        (site / name).write_bytes(data)
    files = tuple(sorted(payload))
    return SiteBuild(site=site, files=files, sizes={n: len(payload[n]) for n in files},
                     notes=tuple(notes))


def verify_site(site: Path) -> list[str]:
    """Re-check a built directory: exactly the allowlist, no forbidden bytes,
    every link resolving. Empty list means clean."""
    problems: list[str] = []
    if not site.is_dir():
        return [f"no site directory at {site}"]
    names = {p.name for p in site.iterdir()}
    extra, missing = names - SITE_FILES - OPTIONAL_FILES, SITE_FILES - names
    if extra:
        problems.append(f"files outside the allowlist: {sorted(extra)}")
    if missing:
        problems.append(f"allowlisted files missing: {sorted(missing)}")
    for name in sorted(names & SITE_FILES):
        data = (site / name).read_bytes()
        problems.extend(scan_bytes(name, data))
        problems.extend(_links_resolve(name, data))
    if FEED_FILE in names:
        data = (site / FEED_FILE).read_bytes()
        problems.extend(scan_bytes(FEED_FILE, data))
        try:
            feed = json.loads(data)
            if not isinstance(feed, dict) or feed.get("schema") != FEED_SCHEMA:
                problems.append(f"{FEED_FILE}: not a {FEED_SCHEMA} feed")
            else:
                allowed = {"schema", "board", "sources", "actions", "ir_traps", "ir_tags_as_of",
                           *FEED_TOP}
                if set(feed) - allowed:
                    problems.append(f"{FEED_FILE}: fields outside the allowlist: "
                                    f"{sorted(set(feed) - allowed)}")
        except json.JSONDecodeError:
            problems.append(f"{FEED_FILE}: not JSON")
    return problems
