"""save_grades.py — add finished weeks to the repository's grade ledger.

    SEASON_GRADES=<base64> python scripts/cloud/save_grades.py COMMITTED_DIR

The cloud build grades a week by itself (`grade_week.py --finished`), but its
ledger lives in an Actions cache and a 14-day run artifact. The build hands
its season ledger over as text, a job output, and this adds the weeks that
`data/ledger/grades/season<YYYY>.csv` lacks.

  * A week the repository already has is never touched: every old line keeps
    its bytes, so a grade someone made by hand stands.
  * One row a week. Of two carried rows for one week the later grade wins,
    as on the board (`gridiron.grading.one_per_week`).
  * The repository is public. A row holds numbers, UTC times and an archive
    name, or the whole ledger is refused and nothing is written.
  * One season at a time: the newest committed one or the one after it.

A changed header is refused too: when `grade_week.FIELDS` changes, commit the
season file with its new header by hand, and the next build goes on from it.
A new season's file takes the newest committed file's header.

Standard library only: the job that runs it may write to the repository, so it
installs nothing. Exit 1 = refused.
"""
from __future__ import annotations

import base64
import binascii
import os
import re
import sys
from pathlib import Path

ARCHIVE = re.compile(r"week(\d{2})_\d{8}T\d{6}Z_[0-9a-f]{8}\.json")
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00")
# Counts and rates, as Python writes them (a tiny rate is 5e-05); an account or
# league id is longer than six digits.
NUMBER = re.compile(r"(-?\d{1,6}(\.\d+)?(e-\d\d)?)?", re.ASCII)
WEEK = re.compile(r"[1-9]|1[0-8]")
TIMES = ("archive_built", "graded_at")
EOL = b"\r\n"


class Refused(ValueError):
    pass


def parse(data: bytes, season: str, expected: bytes | None = None) -> tuple[bytes, list[tuple[int, str, bytes]]]:
    """The header line, and (week, graded_at, line) per row; lines keep their bytes."""
    if not data.endswith(EOL) or not data.isascii():
        raise Refused("not a ledger as grade_week.py writes it")
    header, *lines = data[:-2].split(EOL)
    if expected is not None and header != expected:
        raise Refused("the carried header is not the committed one")
    columns = header.decode().split(",")
    if len(set(columns)) != len(columns) or not {"season", "week", "archive", *TIMES} <= set(columns):
        raise Refused("unknown header")
    rows = []
    for n, line in enumerate(lines, 2):
        values = line.decode().split(",")
        if len(values) != len(columns):
            raise Refused(f"line {n}: {len(values)} values for {len(columns)} columns")
        row = dict(zip(columns, values))
        archive = ARCHIVE.fullmatch(row["archive"])
        if (row["season"] != season or not WEEK.fullmatch(row["week"])
                or not archive or int(archive[1]) != int(row["week"])):
            raise Refused(f"line {n}: season, week and archive do not agree")
        for column, value in row.items():
            if column != "archive" and not (TIME if column in TIMES else NUMBER).fullmatch(value):
                raise Refused(f"line {n}: {column} holds something else than expected")
        rows.append((int(row["week"]), row["graded_at"], line))
    return header, rows


def add_missing(committed: bytes, carried: bytes, season: str) -> tuple[bytes, list[int]]:
    """The committed ledger with the weeks it lacks, and which those are."""
    header, old = parse(committed, season)
    _, rows = parse(carried, season, header)
    have = {week for week, _, _ in old}
    new = {week: (week, at, line) for week, at, line in sorted(rows, key=lambda r: r[1])
           if week not in have}
    if not new:
        return committed, []
    lines = [line for _, _, line in sorted([*old, *new.values()], key=lambda r: r[0])]
    return EOL.join([header, *lines]) + EOL, sorted(new)


def handed_over(text: str, newest: int) -> tuple[bytes, str]:
    """The ledger in the job output, and which season it is."""
    try:
        data = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise Refused("not what the build hands over") from None
    seasons = {line.split(b",")[0] for line in data.split(EOL)[1:-1]}
    for season in (str(newest), str(newest + 1)):
        if seasons == {season.encode()}:
            return data, season
    raise Refused("not one season, the newest committed or the next")


def main(argv: list[str]) -> int:
    committed_dir = Path(argv[0])
    text = os.environ.get("SEASON_GRADES", "")
    if not text:
        print("[grades] this run handed over no ledger")
        return 0
    try:
        last = max(committed_dir.glob("season*.csv"))
        carried, season = handed_over(text, int(last.stem[6:]))
        target = committed_dir / f"season{season}.csv"
        committed = last.read_bytes()
        if target != last:                # a new season starts from the last header
            committed = committed.split(EOL)[0] + EOL
        ledger, weeks = add_missing(committed, carried, season)
    except Refused as err:
        print(f"::warning::Season grades not saved: {err}")
        return 1
    print(f"[grades] {season}: " + (f"added week {', '.join(map(str, weeks))}" if weeks else "nothing new"))
    if weeks:
        target.write_bytes(ledger)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
