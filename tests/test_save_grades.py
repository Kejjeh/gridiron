"""The season's grades reach the repository by themselves (scripts/cloud/save_grades.py).

Weeks 12 on lived only in an Actions cache and a 14-day run artifact. The
script half is tested on the committed ledger plus made-up later weeks. The
workflow half runs the job's own shell lines against a local repository; the
real token and cache are proved only by the first run on main.
"""
from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import test_grade_week as G

ROOT = Path(__file__).resolve().parent.parent
DASH = (ROOT / ".github" / "workflows" / "dashboard-artifact.yml").read_text("utf-8")
SCRIPT = ROOT / "scripts" / "cloud" / "save_grades.py"
_spec = importlib.util.spec_from_file_location("save_grades", SCRIPT)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)

# Weeks 3 to 11 as committed before this existed, whatever was saved since.
_all = (ROOT / "data" / "ledger" / "grades" / "season2026.csv").read_bytes().split(b"\r\n")
OLD = b"\r\n".join(_all[:10]) + b"\r\n"
HEADER = _all[0].decode().split(",")
LAST = dict(zip(HEADER, _all[9].decode().split(",")))


def row(week: int, graded: str = "2026-12-08T07:00:00+00:00", **changed) -> bytes:
    r = {**LAST, "week": str(week), "archive": f"week{week:02d}_20261206T174600Z_0a1b2c3d.json",
         "graded_at": graded, **changed}
    return ",".join(r[c] for c in HEADER).encode() + b"\r\n"


def weeks(ledger: bytes) -> list[int]:
    return [int(line.split(b",")[1]) for line in ledger.split(b"\r\n")[1:-1]]


def test_new_weeks_are_added_and_the_old_lines_keep_their_bytes():
    late, early = row(12, "2026-12-02T07:00:00+00:00"), row(12, "2026-12-01T07:00:00+00:00", decisions="1")
    other_11 = row(11, "2026-12-09T07:00:00+00:00", decisions="1")
    # carried out of order, with week 12 graded twice and another grade of week 11
    carried = OLD + row(14) + late + early + other_11 + row(13)
    got, added = sg.add_missing(OLD, carried, "2026")
    assert added == [12, 13, 14]
    assert got == OLD + late + row(13) + row(14)
    assert weeks(got) == list(range(3, 15)), "one row a week, in order"
    assert got.count(b"\n") == got.count(b"\r\n") == 13
    assert sg.add_missing(got, carried, "2026") == (got, []), "a second run changes nothing"


def test_a_missing_week_goes_where_it_belongs():
    held = b"\r\n".join(OLD.split(b"\r\n")[:-1]) + b"\r\n" + row(13)
    assert sg.add_missing(held, OLD + row(12) + row(13), "2026") == (OLD + row(12) + row(13), [12])


@pytest.mark.parametrize("carried, why", [
    (OLD + row(12, decisions="A. Player"), "a name"),
    (OLD + row(12, k_n="<b>"), "markup"),
    (OLD + row(12, decisions="1234567890123456789"), "an id, not a count"),
    (OLD + row(12, archive="week12_roster.json"), "not an archive name"),
    (OLD + row(12, archive="week13_20261206T174600Z_0a1b2c3d.json"), "week and archive disagree"),
    (OLD + row(19), "no such week"),
    (OLD + row(12, season="2025"), "another season"),
    (OLD + row(12, graded="Tuesday"), "not a time"),
    (OLD + row(12)[:-2] + b",7\r\n", "a value too many"),
    (OLD + row(12)[:-2], "cut off"),
    ((OLD + row(12)).replace(b"\r\n", b"\n"), "other line ends"),
    ((OLD + row(12)).replace(b"season,week", b"week,season", 1), "another header"),
    (b"", "empty"),
])
def test_anything_but_ledger_rows_is_refused(tmp_path, capsys, carried, why):
    src, dst = tmp_path / "carried", tmp_path / "repo"
    for d, data in ((src, carried), (dst, OLD)):
        d.mkdir()
        (d / "season2026.csv").write_bytes(data)
    assert sg.main([str(src), str(dst)]) == 1, why
    assert (dst / "season2026.csv").read_bytes() == OLD, why
    out = capsys.readouterr().out
    assert out.startswith("::warning::") and "Player" not in out


def test_a_new_season_starts_its_own_file(tmp_path):
    src, dst = tmp_path / "carried", tmp_path / "repo"
    src.mkdir(), dst.mkdir()
    (dst / "season2026.csv").write_bytes(OLD)
    first = row(1, season="2027")
    (src / "season2027.csv").write_bytes(OLD.split(b"\r\n")[0] + b"\r\n" + first)
    assert sg.main([str(src), str(dst)]) == 0
    assert (dst / "season2027.csv").read_bytes() == OLD.split(b"\r\n")[0] + b"\r\n" + first
    assert (dst / "season2026.csv").read_bytes() == OLD


def test_what_the_grader_writes_is_what_the_saver_accepts(tmp_path):
    """A refusal is only a warning in a green run, so a change to the grader
    that the saver would refuse has to fail here. New columns: commit the
    season file with its new header in the same change."""
    assert HEADER == list(G.GW.FIELDS)
    archives, actuals = G._setup(tmp_path)
    assert G.GW.main(["--week", "3", "--season", "2026", "--archives", str(archives),
                      "--before", "2026-09-27T17:00:00Z", "--actuals-record", str(actuals),
                      "--grades-dir", str(tmp_path / "carried")]) == 0
    carried = (tmp_path / "carried" / "season2026.csv").read_bytes()
    header_only = OLD.split(b"\r\n")[0] + b"\r\n"
    assert sg.add_missing(header_only, carried, "2026") == (carried, [3])


# ---------------------------------------------------- the workflow's job

JOB = DASH[DASH.index("\n  save_grades:"):] if "\n  save_grades:" in DASH else ""


def test_the_job_may_write_but_only_on_main_and_away_from_the_build():
    condition = JOB[JOB.index("if: >-") + 6:JOB.index("    runs-on:")]
    assert " ".join(condition.split()) == (
        "!cancelled() && needs.render.result != 'skipped' && github.ref == 'refs/heads/main' && "
        "(github.event_name == 'schedule' || github.event_name == 'workflow_dispatch')")
    for wanted in ("needs: render", "timeout-minutes: 5", "\n    continue-on-error: true\n", "permissions:\n      contents: write\n    steps:", "ref: main"):
        assert wanted in JOB, wanted
    for forbidden in ("pip ", "secrets.", "--force", "-f ", "pull_request",
                      "persist-credentials"):      # the push needs the checkout's token
        assert forbidden not in JOB, forbidden
    assert "save_grades" not in DASH[:DASH.index("\n  save_grades:")], "nothing waits for it"


def test_it_reads_exactly_the_store_the_build_saved():
    assert '--carry-grades "$CARRY_DIR/grades"' in DASH and ".carry/grades " in JOB
    before, save = DASH.split("actions/cache/save@")
    assert before.rsplit("- name:", 1)[1].count("if: always()") == 1, "also after a failed render"
    key = re.search(r"key: (.+)", save)[1]
    assert re.search(r"CARRY_DIR: (.+)", DASH)[1] == re.search(r"path: (.+)", JOB)[1] == ".carry"
    assert key == re.search(r"key: (.+)", JOB)[1] == "gridiron-decisions-${{ github.run_id }}"
    assert "restore-keys" not in JOB, "an older run's store is not this run's"


def _shell(step: str) -> str:
    body = JOB[JOB.index(f"- name: {step}"):].split("run: ", 1)[1]
    if not body.startswith("|"):
        return body.split("\n", 1)[0]
    lines = body.split("\n")[1:]
    return "\n".join(l[10:] for l in lines[:next((i for i, l in enumerate(lines) if l and not l.startswith(" " * 10)), len(lines))])


@pytest.mark.skipif(not (shutil.which("git") and shutil.which("bash")), reason="needs git and bash")
def test_the_jobs_own_commands_commit_only_the_ledger_and_only_once(tmp_path):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
           "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"}
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "python3").symlink_to(sys.executable)

    def git(*args, cwd):
        return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout.strip()

    me = ("-c", "user.name=t", "-c", "user.email=t@example.test")
    origin, seed = tmp_path / "origin.git", tmp_path / "seed"
    git("init", "-q", "--bare", "-b", "main", str(origin), cwd=tmp_path)
    git("clone", "-q", str(origin), str(seed), cwd=tmp_path)
    git("checkout", "-q", "-B", "main", cwd=seed)
    (seed / "data/ledger/grades").mkdir(parents=True)
    (seed / "data/ledger/grades/season2026.csv").write_bytes(OLD)
    (seed / "scripts/cloud").mkdir(parents=True)
    shutil.copy(SCRIPT, seed / "scripts/cloud")
    git("add", "-A", cwd=seed)
    git(*me, "commit", "-qm", "seed", cwd=seed)
    git("push", "-q", "origin", "main", cwd=seed)

    def build(name: str, between=None) -> int:
        """One run of the job on a fresh checkout, with a store that also holds roster files."""
        work = tmp_path / name
        git("clone", "-q", str(origin), str(work), cwd=tmp_path)
        (work / ".carry/grades").mkdir(parents=True)
        (work / ".carry/grades/season2026.csv").write_bytes(OLD + row(12) + row(13))
        (work / ".carry/roster.json").write_text("{}")
        (work / "data/ledger/decisions").mkdir()
        (work / "data/ledger/decisions/week12.json").write_text("{}")
        for step in ("Add the weeks the repository lacks", "Commit them, if there were any"):
            if between and step.startswith("Commit"):
                between()
            code = subprocess.run(["bash", "-e", "-c", _shell(step)], cwd=work, env=env, capture_output=True).returncode
            if code:
                return code
        return 0

    def someone_pushes():
        (seed / "note.txt").write_text("x")
        git("add", "-A", cwd=seed)
        git(*me, "commit", "-qm", "note", cwd=seed)
        git("push", "-q", "origin", "main", cwd=seed)

    assert build("raced", someone_pushes) != 0
    assert git("log", "--format=%s", "main", cwd=origin) == "note\nseed", "a lost race overwrites nothing"
    assert build("first") == 0
    assert git("show", "--format=%an <%ae>", "--name-only", "main", cwd=origin).split("\n\n") == [
        "github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com>",
        "data/ledger/grades/season2026.csv"]
    assert subprocess.run(["git", "show", "main:data/ledger/grades/season2026.csv"], cwd=origin, env=env,
                          capture_output=True).stdout == OLD + row(12) + row(13)
    head = git("rev-parse", "main", cwd=origin)
    assert build("second") == 0
    assert git("rev-parse", "main", cwd=origin) == head, "nothing new, no commit"
