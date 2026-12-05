"""Both published pages link out to the owner's live-game site, GameZone
(owner request 2026-12-04: "add a link on Gridiron to Game Zone"). The link
is external (a scheme), so the publication allowlist's relative-link check
leaves it alone, and it never takes aria-current."""
from __future__ import annotations

from gridiron import theme
from gridiron.publication import _links_resolve

GAMEZONE = "https://kejjeh.github.io/nfl-gamezone/"


def test_the_nav_links_out_to_gamezone_on_every_page():
    for active in ("gameday", "board", "radar"):
        nav = theme.nav_html(active)
        assert f'href="{GAMEZONE}"' in nav
        assert 'rel="noopener"' in nav
        assert nav.count("aria-current") == 1           # only the page being shown
        # the internal pages are all still there, in order, before it
        hrefs = [h for _, _, h in theme.NAV]
        assert [nav.index(f'href="{h}"') for h in hrefs] == sorted(
            nav.index(f'href="{h}"') for h in hrefs)
        assert nav.index(GAMEZONE) > nav.index(f'href="{hrefs[-1]}"')


def test_an_external_link_passes_the_publication_link_check():
    page = ("<html><body>" + theme.nav_html("board") + "</body></html>").encode()
    assert _links_resolve("dashboard_latest.html", page) == []
