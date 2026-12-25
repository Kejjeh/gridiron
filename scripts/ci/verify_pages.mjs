// Opens the two packaged pages in jsdom and uses them the way a person would.
// Run by verify.py, which builds the site; the numbers are its hand sums.
//
//   node scripts/ci/verify_pages.mjs <site directory> <directory holding node_modules/jsdom>
//
// Offline: fetch() answers from the site directory and the made-up Sleeper
// replies below, and anything else fails the run. jsdom has no layout engine,
// so nothing here sees CSS. The last line is "pages done" only if it got there.
import { createRequire } from 'node:module';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { join, resolve } from 'node:path';

process.exitCode = 1;
const [SITE, DEPS] = process.argv.slice(2).map((p) => resolve(p));
const { JSDOM, VirtualConsole } = createRequire(join(DEPS, 'x.js'))('jsdom');
const HOST = 'http://localhost:8765/gridiron/';
const BOARD = 'dashboard_latest.html', GAMEDAY = 'gameday_latest.html';

const problems = [], unknown = [];
const check = (name, ok, got) => console.log(`  ${ok ? 'ok  ' : 'FAIL'}  ${name}${ok || got === undefined ? '' : `\n          got: ${String(got).slice(0, 500)}`}`);
process.on('unhandledRejection', (e) => problems.push(`unhandled rejection: ${e?.message || e}`));

let sleeper = null;          // path -> { status, body }, set by the Game Day run
let served = null;           // text to serve instead of the board, for the newer-build check
function open(page, clock, hash = '') {
  const vc = new VirtualConsole();
  for (const level of ['error', 'warn']) vc.on(level, (...a) => problems.push(`console.${level}: ${a.join(' ')}`));
  vc.on('jsdomError', (e) => { if (!/Not implemented/.test(e.message)) problems.push(`page error: ${e.message}`); });
  const shift = Date.parse(clock) - Date.now();
  const dom = new JSDOM(readFileSync(join(SITE, page), 'utf8'), {
    url: HOST + page + hash, runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      // The reader's clock: the frozen instant, still ticking.
      const Real = w.Date;
      w.Date = class extends Real {
        constructor(...a) { if (a.length) super(...a); else super(Real.now() + shift); }
        static now() { return Real.now() + shift; }
      };
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = () => {};
      w.fetch = async (input) => {
        const url = new URL(String(input?.url || input), HOST);
        const headers = { date: new Date(w.Date.now()).toUTCString() };
        const answer = sleeper?.(url.href);
        if (answer) return new Response(JSON.stringify(answer.body ?? null), { status: answer.status || 200, headers });
        const file = url.href.startsWith(HOST) ? url.pathname.slice('/gridiron/'.length) : '';
        if (file && existsSync(join(SITE, file))) return new Response(served ?? readFileSync(join(SITE, file)), { status: 200, headers });
        unknown.push(url.href);
        return new Response('', { status: 404 });
      };
    },
  });
  const d = dom.window.document;
  return {
    w: dom.window, d, $: (s) => d.querySelector(s), $$: (s) => [...d.querySelectorAll(s)],
    text: (s) => (d.querySelector(s)?.textContent || '').replace(/\s+/g, ' ').trim(),
    set(s, value, event) { const el = d.querySelector(s); el.value = value; el.dispatchEvent(new dom.window.Event(event, { bubbles: true })); },
  };
}
const settle = async (fn, ms = 5000) => { const end = Date.now() + ms; while (Date.now() < end && !fn()) await new Promise((r) => setTimeout(r, 10)); return fn(); };
function quiet(step, p) {
  const found = problems.splice(0);
  if (p.$('.planted')) found.push(`markup from a player's name was rendered in #${p.$('.planted').closest('[id]')?.id}`);
  check(`${step}: no errors or planted markup`, !found.length, found.slice(0, 4).join(' | '));
}
/** Every link that stays on the site opens a packaged file and an id that is there. */
function deadLinks(p, page) {
  const files = readdirSync(SITE);
  return p.$$('a[href]').map((a) => new URL(a.getAttribute('href'), HOST + page)).filter((u) => u.href.startsWith(HOST)).filter((u) => {
    const file = u.pathname.slice('/gridiron/'.length);
    if (!files.includes(file)) return true;
    const id = decodeURIComponent(u.hash.slice(1));
    return id && !(file === page ? p.d.getElementById(id) : readFileSync(join(SITE, file), 'utf8').includes(`id="${id}"`));
  }).map((u) => u.pathname + u.hash);
}

/* ---------- the board, five minutes after it was built ---------- */
{
  const p = open(BOARD, '2026-09-26T12:05:00Z');
  const shown = () => p.$$('#radar-list li.rrow').filter((r) => !r.hasAttribute('hidden')).map((r) => r.getAttribute('data-name').split(/[ <]/)[0]).join(' ');
  const desk = p.text('body');
  check('the board leads with the two pickups and what each costs',
    /Pick one: Caleb Williams or Ned Foss/.test(desk) && /Gain\s*\+6\.48 \/ \+5\.12 pts/.test(desk) && /Drop\s*Tyler Higbee/.test(desk), p.text('main').slice(0, 900));
  check('it warns that the IR slot has locked the lineup', /LOCKED in Sleeper until you fix the IR slot: Isaiah Likely/.test(desk));
  check('the matchup reads 103.4', /Matchup: 103\.4 vs/.test(desk), desk.match(/Matchup: .{60}/)?.[0]);
  check('free agents come best verdict first', shown() === 'caleb ned drake abe', shown());
  for (const [by, want] of [['proj', 'caleb drake ned abe'], ['name', 'abe caleb drake ned'], ['verdict', 'caleb ned drake abe']]) {
    p.set('#radar-s', by, 'change');
    check(`sorted by ${by}: ${want}`, shown() === want, shown());
  }
  p.set('#radar-q', 'CLE', 'input');
  check('searching a team finds its one player', shown() === 'ned' && /Showing 1 of 4/.test(p.text('#radar-count')), `${shown()} / ${p.text('#radar-count')}`);
  p.set('#radar-q', 'nobody', 'input');
  check('a search with no match says so', shown() === '' && !p.$('#radar-empty').hidden, shown());
  p.set('#radar-q', '', 'input');
  p.$('#radar-pos [data-pos="QB"]').click();
  check('the QB button leaves the two quarterbacks', shown() === 'caleb drake' && p.$('#radar-pos [data-pos="QB"]').getAttribute('aria-pressed') === 'true', shown());
  p.set('#radar-v', 'LINEUP', 'change');
  check('and with "lineup gains" only the one that helps', shown() === 'caleb', shown());
  p.w.location.hash = '#fa-99102';
  await settle(() => shown().includes('ned'));
  check('a link to a hidden player clears the filters and opens him', shown().includes('ned') && p.$('#fa-99102 details').open, shown());
  check('every link on the board leads somewhere', !deadLinks(p, BOARD).length, deadLinks(p, BOARD).join(' '));
  p.$('#snap-check').click();
  await settle(() => /latest published build/.test(p.text('#snap-status')));
  check('Check now says this is the latest build', /latest published build/.test(p.text('#snap-status')), p.text('#snap-status'));
  quiet('the board', p);
  p.w.close();
}
{
  // The same file, still open after Sunday's first kickoff.
  const p = open(BOARD, '2026-09-27T18:00:00Z');
  const live = p.$$('li.rrow[data-verdict="LINEUP"]').length;
  check('left open past kickoff, it withdraws every move', live === 0 && !p.$('#validity').hidden && /expired|passed/i.test(p.text('#validity')), `${live} still LINEUP; ${p.text('#validity')}`);
  const built = p.$('meta[name="gridiron-build"]').getAttribute('content');
  served = readFileSync(join(SITE, BOARD), 'utf8').replace(`name="gridiron-build" content="${built}"`, 'name="gridiron-build" content="2026-09-27T17:45:00+00:00"');
  p.$('#snap-check').click();
  await settle(() => p.$('#snap-banner').classList.contains('show'));
  check('and offers the newer build once one is published', /newer build/i.test(p.text('#snap-banner')) && p.$('#snap-banner').classList.contains('show'), p.text('#snap-status'));
  served = null;
  quiet('the stale board', p);
  p.w.close();
}

/* ---------- Game Day, then one tap on Refresh ---------- */
{
  const p = open(GAMEDAY, '2026-09-27T21:01:00Z');
  const score = () => p.$$('#gd-score .pts').map((e) => e.textContent).join(' ');
  const line = (name) => p.$$('#gd-mine li').find((l) => l.querySelector('.name')?.textContent.startsWith(name));
  check('Game Day opens on 62.10 to 46.64, ahead by 15.46', score() === '62.10 46.64' && /ahead by 15\.46/.test(p.text('#gd-score')), p.text('#gd-score'));
  check('a starter with no score yet shows a dash, not 0', line('SEA')?.querySelector('.pts').textContent === '—', line('SEA')?.textContent);
  check('a name with markup in it shows as text', /<\/script><i class="planted">/.test(line('Kenneth Walker')?.textContent || ''), line('Kenneth Walker')?.textContent);
  check('every link on Game Day leads somewhere', !deadLinks(p, GAMEDAY).length, deadLinks(p, GAMEDAY).join(' '));

  // The defense's 5.00 arrives and the other side's receiver goes from 8.00 to
  // 14.50: 63.10 known + 5.00 = 68.10, 46.64 + 6.50 = 53.14, a lead of 14.96.
  const page = JSON.parse(p.$('#gd-data').textContent);
  const rows = structuredClone(page.snapshot.rows);
  const mine = rows.find((r) => r.roster_id === 1), theirs = rows.find((r) => r.roster_id === 2);
  mine.starters_points = [14.8, 10.2, 0, 17.1, 6.3, 0, 0, 7.7, 7, 5];
  mine.points = 68.1;
  theirs.starters_points[3] = 14.5;
  theirs.points = 53.14;
  const games = page.feed.rows.map((g) => ({ ...g, status: g.status === 'in_game' ? 'complete' : g.status }));
  let limited = false;
  sleeper = (url) => {
    if (/^https:\/\/api\.sleeper\.app\/v1\/state\/nfl$/.test(url)) return { body: { season: '2026', week: 3, season_type: 'regular' } };
    if (/^https:\/\/api\.sleeper\.app\/v1\/league\/TESTLEAGUE\/matchups\/3$/.test(url)) return limited ? { status: 429 } : { body: rows };
    if (/^https:\/\/api\.sleeper\.(app|com)\/schedule\/nfl\/regular\/2026$/.test(url)) return { body: games };
    return null;
  };
  p.$('#gd-refresh').click();
  await settle(() => !p.$('#gd-refresh').disabled);
  check('Refresh brings 68.10 to 53.14, ahead by 14.96', score() === '68.10 53.14' && /ahead by 14\.96/.test(p.text('#gd-score')), p.text('#gd-score') + p.text('#gd-status'));
  check('and lists what changed', /8\.00 -> 14\.50/.test(p.text('#gd-changes')) && /PLAYING -> FINAL/.test(p.text('#gd-changes')), p.text('#gd-changes'));
  check('the defense now has its 5.00', line('SEA')?.querySelector('.pts').textContent === '5.00', line('SEA')?.textContent);

  limited = true;
  p.w.gridironGameDay.tune({ skewMs: 60000 });      // a minute later: past the page's own throttle
  p.$('#gd-refresh').click();
  await settle(() => !p.$('#gd-refresh').disabled);
  check('a refused refresh says so and keeps the score', score() === '68.10 53.14' && /failed/i.test(p.text('#gd-status')) && /STALE/.test(p.text('#gd-modepill')), `${p.text('#gd-modepill')} ${p.text('#gd-status')}`);
  quiet('Game Day', p);
  p.w.close();
}

check('the pages asked for no address outside this list', !unknown.length, [...new Set(unknown)].join(' '));
console.log('pages done');
process.exit(0);
